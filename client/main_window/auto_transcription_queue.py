"""AutoTranscriptionQueueMixin — the queue behind AutoTranscriptionMixin.

What enters the queue of the automatic transcription and what is kept of it:
the arrivals, the ones still owed from the last session (pending_store.py), the
old messages the user asks for in Settings, and what is done over a whole batch
(queue_batch.py). auto_transcription.py runs one message and stores its text.

* **Ids, not messages.** An item is (jid, message id, message, arrived). Only an
  arrival carries its message, and only while few arrivals wait: it may not be
  in the database yet. The rest is read when its turn comes, which is also when
  it is judged again (deleted, decided by hand, chat locked meanwhile).
  `arrived` is None for an old message: only one that has just arrived may not
  be in the database yet, or be downloading.
* **One rule for every way in** (`_auto_transcription_wanted_in()`): an
  arrival, the button in Settings, the resume and the turn itself ask it.
* Everything here but `_auto_queue_connected()` and
  `transcription_settings_applied()` may be called off the UI thread.
"""

import logging
import math
import threading
import time

import wx

from core.transcription import (
    auto_queue,
    gpu_gate,
    pending_store,
    queue_batch,
    residency,
    statuses,
    stored as stored_transcription,
)

#: With no connection there is nothing to try every minute: the reconnection
#: wakes the queue, and this is only the longest it waits without one.
_OFFLINE_SECONDS = 900.0
#: By this long after it arrived a message is in the database, or was deleted.
_WRITTEN_SECONDS = 600.0


class AutoTranscriptionQueueMixin:
    """The automatic transcription's queue, for MainWindow."""

    # ── What may enter ───────────────────────────────────────────────────────

    def _auto_transcription_wanted_in(self, remote_jid: str) -> bool:
        """Whether messages of this conversation are transcribed locally and
        automatically now. Raises when the lock cannot be read."""
        if not self._local_auto_transcription_for(remote_jid) or self.is_chat_locked(remote_jid):
            return False
        # A model chosen explicitly whose cache is off would run for
        # nothing: the result could not be kept in the line.
        _backend, model = stored_transcription.selection_from_settings(self.settings)
        return model == "auto" or stored_transcription.cache_enabled_for(self.settings, model)

    def _auto_chat_jid(self, remote_jid: str) -> str:
        """The conversation's phone JID when it is known, so that one message
        filed under its @lid too has a single key."""
        jid = self._normalize_jid(remote_jid)
        return (getattr(self, "_lid_to_phone", None) or {}).get(jid) or jid

    def _auto_storage_jids(self, remote_jid: str) -> list:
        """Every JID the message's rows may be under. *remote_jid* itself too:
        its phone may have been learned since it was queued."""
        jids = self._transcription_storage_jids(self._auto_chat_jid(remote_jid))
        return jids if remote_jid in jids else jids + [remote_jid]

    def _auto_transcription_queue_get(self):
        queue = getattr(self, "_auto_transcription_queue", None)
        if queue is None:
            queue = auto_queue.AutoTranscriptionQueue(
                self._run_auto_transcription, priority=self._auto_transcription_first,
                on_idle=self._auto_queue_idle, waits_in_pause=True,
                lifted_limit=pending_store.MAX_ENTRIES)
            self._auto_transcription_queue = queue
        return queue

    def _submit_auto_transcription(self, remote_jid: str, msg: dict) -> str:
        """Queue a message that just arrived."""
        key = (self._auto_chat_jid(remote_jid), (msg.get("key") or {}).get("id", ""))
        keep = auto_queue.option_on(self.settings, auto_queue.SETTING_RESUME_PENDING)
        queue = self._auto_transcription_queue_get()
        # Keeping the queue means keeping all of it, in this session too.
        queue.max_pending = pending_store.MAX_ENTRIES if keep else auto_queue.MAX_PENDING
        # Behind this many it is most likely in the database by its turn. Not
        # `pending`: an arrival goes ahead of the old messages.
        carried = msg if queue.arrivals < auto_queue.MAX_PENDING else None
        answer = queue.submit(key, (*key, carried, time.monotonic()))
        # Not DUPLICATE: one already done must not come back on the next start.
        if keep and answer in (auto_queue.ACCEPTED, auto_queue.FULL):
            store = self._pending_transcriptions_get()
            if store is not None:
                store.add(*key)
        return answer

    def _auto_transcription_first(self, item) -> bool:
        """Whether a queued run goes ahead: the open conversation's, if chosen."""
        return (auto_queue.option_on(self.settings, auto_queue.SETTING_OPEN_CHAT_FIRST)
                and self._auto_chat_is_open(item[0]))

    def _auto_chat_is_open(self, remote_jid: str) -> bool:
        panel = getattr(self, "conversations_panel", None)
        conversation = getattr(panel, "conversation", None)
        if not isinstance(conversation, dict):
            return False
        return self._chat_jids_equivalent(
            self._normalize_jid(conversation.get("remoteJid", "")),
            self._normalize_jid(remote_jid))

    # ── The message, when its turn comes (worker thread) ─────────────────────

    def _auto_message_now(self, remote_jid: str, msg_id: str, carried, arrived=None):
        """(message or None, answer) for a queued message: what to transcribe,
        or what the queue is told instead."""
        records = [carried] if carried else []
        db = getattr(self, "db", None)
        if db is not None:
            for jid in self._auto_storage_jids(remote_jid):
                record = db.get_message_by_id(jid, msg_id)
                if record:
                    records.append(record)
        if not records:
            # A full resync (F5) empties the tables and fills them again:
            # until it ends, not found does not mean gone.
            if getattr(self, "_initial_sync_running", False):
                return None, auto_queue.LATER
            # An arrival is written by a pool that also downloads media, and
            # "open conversation first" can take it before that: a few tries.
            # Not for long: each one puts the whole queue off.
            fresh = arrived is not None and time.monotonic() - arrived < _WRITTEN_SECONDS
            return None, auto_queue.RETRY if fresh else auto_queue.SKIPPED
        # Any copy of it withdrawn or decided meanwhile is the answer for all.
        if not all(auto_queue.eligible(record, max_age=math.inf) for record in records):
            return None, auto_queue.SKIPPED
        return records[0], None

    # ── The button in Settings: old messages with no transcription ──────────

    def find_untranscribed(self) -> list:
        """The keys, newest first, of every received audio or video in the
        database with no transcription that the queue would take: no locked
        chat, no conversation with the automatic transcription off, no media
        that will not be downloaded again. Off the UI thread; the rows are
        decrypted here, not on the database's."""
        wanted, found, decided = {}, {}, set()
        for message_type in auto_queue.AUTO_TYPES:
            place = None
            while True:
                rows = self.db.get_received_rows_of_type(message_type, place)
                if not rows:
                    break
                place = tuple(rows[-1][2:4])
                for remote_jid, token, timestamp, _rowid in rows:
                    if remote_jid == statuses.STATUS_JID:
                        continue
                    if remote_jid not in wanted:
                        wanted[remote_jid] = self._auto_wanted_or_not(remote_jid)
                    if not wanted[remote_jid]:
                        continue
                    msg = self.db.decrypt_message_json(token) or {}
                    msg_id = (msg.get("key") or {}).get("id", "")
                    if (auto_queue.eligible(msg, max_age=math.inf)
                            and not self.is_media_cleaned(msg_id)
                            and msg_id not in self._media_failed_ids):
                        # One conversation can be filed under two JIDs.
                        found.setdefault(
                            msg_id, (timestamp, self._auto_chat_jid(remote_jid)))
                    elif stored_transcription.has_decision(msg, False):
                        decided.add(msg_id)
        newest = sorted(((timestamp, jid, msg_id)
                         for msg_id, (timestamp, jid) in found.items()
                         if msg_id not in decided), reverse=True)
        return [(jid, msg_id) for _timestamp, jid, msg_id in newest]

    def search_untranscribed(self, on_found) -> None:
        """find_untranscribed() on a thread of its own; on_found(keys, or None
        when it failed) on the UI thread, which is where this is called. One
        search at a time whatever window asks: asked again meanwhile, the last
        one to ask gets the answer."""
        searching = getattr(self, "_untranscribed_listener", None) is not None
        self._untranscribed_listener = on_found
        if searching:
            return

        def _found(keys):
            listener, self._untranscribed_listener = self._untranscribed_listener, None
            listener(keys)

        def _search():
            try:
                keys = self.find_untranscribed()
            except Exception as exc:
                logging.warning("[transcription] looking for old audio failed: %s",
                                type(exc).__name__)
                keys = None
            wx.CallAfter(_found, keys)

        threading.Thread(target=_search, daemon=True,
                         name="winzapp-untranscribed-scan").start()

    def _auto_wanted_or_not(self, remote_jid: str) -> bool:
        try:
            return self._auto_transcription_wanted_in(remote_jid)
        except Exception:
            return False  # Cannot tell whether it is locked: leave it alone.

    def queue_untranscribed(self, keys) -> int:
        """Queue them behind whatever arrives; how many were added."""
        added = self._auto_transcription_queue_get().submit_backlog(
            (key, (*key, None, None)) for key in keys)
        if auto_queue.option_on(self.settings, auto_queue.SETTING_RESUME_PENDING):
            store = self._pending_transcriptions_get()
            if store is not None:
                store.add_many(added)
        return len(added)

    def untranscribed_waiting(self) -> int:
        queue = getattr(self, "_auto_transcription_queue", None)
        return queue.backlog_waiting() if queue is not None else 0

    def drop_untranscribed(self) -> int:
        """Take the old messages off the queue; how many were waiting. The one
        being transcribed is let finish, so it is not counted, as in the question."""
        queue = getattr(self, "_auto_transcription_queue", None)
        waiting = self.untranscribed_waiting()
        dropped = queue.drop_backlog() if queue is not None else []
        store = getattr(self, "_pending_transcriptions", None)
        if store is not None:
            store.remove_many(dropped)
        return waiting

    # ── Kept across a restart ────────────────────────────────────────────────

    def _pending_transcriptions_get(self):
        store = getattr(self, "_pending_transcriptions", None)
        db = getattr(self, "db", None)
        if store is None and db is not None:
            store = self._pending_transcriptions = pending_store.PendingStore(db)
        return store

    def _forget_pending_transcription(self, remote_jid: str, msg_id: str) -> None:
        # None: nothing was kept in this session, so nothing to forget.
        store = getattr(self, "_pending_transcriptions", None)
        if store is not None:
            store.remove(remote_jid, msg_id)

    def _auto_queue_connected(self) -> None:
        """WhatsApp is reachable, or the database has just been opened: run
        what waited for the connection and, once per session, queue what was
        still owed when WinZapp closed."""
        queue = getattr(self, "_auto_transcription_queue", None)
        if queue is not None:
            queue.wake()
        if getattr(self, "_pending_resumed", False):
            return
        if getattr(self, "_wa_connected", False) and getattr(self, "db", None) is not None:
            self._pending_resumed = True
            self._resume_pending_transcriptions()

    def _resume_pending_transcriptions(self) -> None:
        if not auto_queue.option_on(self.settings, auto_queue.SETTING_RESUME_PENDING):
            return
        store = self._pending_transcriptions_get()
        if store is None:
            return
        queue = self._auto_transcription_queue_get()

        def _loaded(keys):
            # On the store's thread. Counts only, never ids: without this a
            # log cannot tell a resume that found nothing from one that never
            # ran. Behind what arrives from now on: these are older.
            added = queue.submit_backlog((key, (*key, None, None)) for key in keys)
            logging.info("[transcription] resuming %d pending transcription(s)", len(added))

        store.load(_loaded)

    def transcription_settings_applied(self) -> None:
        """Settings was applied: what paused the queue may have been fixed
        there, so the next message tries again, and is told about if not."""
        queue = getattr(self, "_auto_transcription_queue", None)
        if queue is not None:
            queue.resume()
        self._auto_pause_notices_get().forget()
        store = self._pending_transcriptions_get()
        if store is None:
            return
        if not auto_queue.option_on(self.settings, auto_queue.SETTING_RESUME_PENDING):
            store.clear()
            return
        if queue is not None:
            # What was queued before "resume on next start" was ticked.
            # Statuses are not kept: they expire, and are not in this table.
            store.add_many(key for key in queue.owed() if key[0] != statuses.STATUS_JID)
        self._resume_pending_transcriptions()

    def _forget_auto_transcriptions(self) -> None:
        """This account's data is about to be wiped: nothing of it may run, or
        be written back to the next account's database."""
        queue = getattr(self, "_auto_transcription_queue", None)
        if queue is not None:
            queue.clear()
            with self._auto_transcription_lock_get():
                current = getattr(self, "_auto_transcription_current", None)
            if current is not None:
                current.cancel()
        store = getattr(self, "_pending_transcriptions", None)
        if store is not None:
            store.reset()

    # ── A batch: the model held, and what is said about it ──────────────────

    def _auto_batch_get(self):
        batch = getattr(self, "_auto_batch", None)
        if batch is None:
            batch = self._auto_batch = queue_batch.Batch()
        return batch

    def _run_auto_transcription(self, item):
        """One queued run, with what concerns the whole batch around it."""
        queue, batch = self._auto_transcription_queue_get(), self._auto_batch_get()
        waiting = queue.pending
        if auto_queue.option_on(self.settings, queue_batch.SETTING_HOLD_MODEL):
            batch.hold(residency.residency, waiting)
        else:
            batch.release(residency.residency)
        self._say_auto_batch(batch.starting(waiting))
        answer = self._run_one_auto_transcription(item)
        if answer not in (auto_queue.LATER, auto_queue.RETRY, auto_queue.SKIPPED):
            # Without this one, which the queue takes off after this.
            self._say_auto_batch(batch.finished_one(queue.pending - 1))
        return answer

    def _auto_queue_idle(self) -> None:
        batch = self._auto_batch_get()
        batch.release(residency.residency)  # Give the memory back at once.
        self._say_auto_batch(batch.idle(self._auto_transcription_queue_get().pending))

    def _say_auto_batch(self, said) -> None:
        if said is None or not auto_queue.option_on(
                self.settings, queue_batch.SETTING_ANNOUNCE):
            return
        key, count = said
        wx.CallAfter(lambda: self.output(self.i18n.t(key).format(count=count)))

    # ── A busy graphics card ─────────────────────────────────────────────────

    def _auto_gpu_gate(self):
        chosen = gpu_gate.policy(self.settings)
        return lambda model_id, backend, wait: gpu_gate.decide(
            chosen, model_id, backend, sleep=wait)

    def _auto_card_is_busy(self) -> None:
        """The gate said to wait: keep what arrives meanwhile, and say so once
        until a run works again."""
        self._auto_transcription_queue_get().lift_limit()
        if getattr(self, "_gpu_busy_said", False):
            return
        self._gpu_busy_said = True
        logging.info("[transcription] the card is busy: automatic transcription waits")
        wx.CallAfter(lambda: self.output(self.i18n.t("transcription_auto_gpu_waiting")))
