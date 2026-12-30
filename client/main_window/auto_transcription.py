"""AutoTranscriptionMixin — part of MainWindow (see main_window/__init__.py).

Transcribes received voice messages and videos on arrival and keeps the text
in the message's line, when Settings > Local transcription > "Automatically transcribe
received voice messages" is on (off by default). Which messages qualify and the
serial queue are core/transcription/auto_queue.py; this is the glue to
MainWindow: the arrival hook, building the run, and storing the result.

* **Never a window, never a sound, never speech** for a message: the text shows
  up in the row (the open conversation repaints it) like an inline
  transcription made by hand. The only sentence spoken is the notice that
  the queue was paused because local transcription is not set up: once for
  each fault, with the reason a run made by hand would give, and not again
  until a run works or the settings are applied (auto_queue.PauseNotices).
* **Locked chats are skipped** (vault or phone lock): a text nobody asked for
  must not be produced for a conversation the user keeps hidden.
* The audio is fetched the way a manual run does (``handle_audio_message``);
  when WinZapp's own auto-download is about to fetch it, the run waits a short
  while for that download instead of starting a second one.
* Nothing is logged about a message: counts and error codes only.
"""

import logging
import math
import threading
import time

import wx

from app_paths import data_path
from core.media_save import is_usable_cache_file
from core.transcription import (
    auto_queue,
    errors as transcription_errors,
    external_models,
    gpu_gate,
    message_run,
    pending_store,
    preferences as transcription_preferences,
    statuses,
    stored as stored_transcription,
    queue_batch,
    residency,
)
from coord_locks import LockTimeout
from core import conversation_auto_ai
from core.utils import auto_download_allows, auto_download_enabled
from ui import transcription_flow

#: How long a run waits for the download already under way before fetching itself.
_DOWNLOAD_WAIT_SECONDS = 45.0
_DOWNLOAD_POLL_SECONDS = 1.0
#: How long quitting waits for the runs it cancelled to clean up after themselves.
_SHUTDOWN_JOIN_SECONDS = 2.0


class AutoTranscriptionMixin:
    """Automatic transcription of received voice messages, for MainWindow."""

    def _local_auto_transcription_for(self, remote_jid: str) -> bool:
        """Whether messages arriving in *remote_jid* are transcribed locally
        and automatically: the conversation's own box (its data window) when
        the user set it, else Settings > Transcription. The box can turn it
        on for one conversation while the setting is off."""
        return conversation_auto_ai.transcription_wanted(
            self.settings, self._normalize_jid(remote_jid),
            conversation_auto_ai.TRANSCRIBE_LOCAL, auto_queue.enabled(self.settings))

    def _maybe_auto_transcribe(self, remote_jid: str, msg: dict) -> None:
        """Queue *msg* for automatic transcription if the conversation wants it.

        Called on the wx thread from on_new_message(), for messages that just
        arrived; cheap when it does not (a few dict lookups).
        """
        try:
            if not self._local_auto_transcription_for(remote_jid):
                return
            if not auto_queue.eligible(
                    msg, max_age=auto_queue.local_max_age_seconds(self.settings)) \
                    or self.is_chat_locked(remote_jid):
                return
            # A model chosen explicitly whose cache is off would run for
            # nothing: the result could not be kept in the line.
            _backend, model = stored_transcription.selection_from_settings(self.settings)
            if model != "auto" and not stored_transcription.cache_enabled_for(
                    self.settings, model):
                return
            self._submit_auto_transcription(remote_jid, msg)
        except Exception as exc:
            # Whatever this does must never cost the arrival of a message; and
            # when it cannot tell whether the chat is locked, it leaves it alone.
            logging.warning("[transcription] could not queue an automatic transcription: %s",
                            type(exc).__name__)

    def _submit_auto_transcription(self, remote_jid: str, msg: dict,
                                   backlog: bool = False) -> str:
        msg_id = (msg.get("key") or {}).get("id", "")
        keep = auto_queue.option_on(self.settings, auto_queue.SETTING_RESUME_PENDING)
        queue = self._auto_transcription_queue_get()
        # Keeping the queue means keeping all of it, in this session too.
        # So does waiting for the card: what arrives during a game is not dropped.
        waiting = gpu_gate.policy(self.settings) == gpu_gate.WAIT
        queue.max_pending = (pending_store.MAX_ENTRIES if keep or waiting
                             else auto_queue.MAX_PENDING)
        answer = queue.submit(
            (remote_jid, msg_id), (remote_jid, msg_id, msg),
            **({"backlog": True} if backlog else {}))
        # Not DUPLICATE: one already done must not come back on the next start.
        if (answer in (auto_queue.ACCEPTED, auto_queue.PAUSED, auto_queue.FULL)
                and keep):
            store = self._pending_transcriptions_get()
            if store is not None:
                store.add(remote_jid, msg_id)
        return answer

    # ── The button in Settings: old messages with no transcription ──────────

    def find_untranscribed(self) -> list:
        """[(jid, msg), ...], newest first: every received audio or video in
        the database with no transcription. Call off the UI thread."""
        found, seen, offset = [], set(), 0
        while True:
            page = self.db.get_messages_of_types(auto_queue.AUTO_TYPES, 500, offset)
            for remote_jid, msg in page:
                if not auto_queue.eligible(msg, max_age=math.inf):
                    continue
                msg_id = msg["key"]["id"]
                if msg_id not in seen:  # One chat can be filed under two JIDs.
                    seen.add(msg_id)
                    found.append((remote_jid, msg))
            if len(page) < 500:
                return found
            offset += len(page)

    def wanted_untranscribed(self, found) -> list:
        """What of `found` the queue would accept: no statuses, locked chats or
        conversations with local automatic transcription off."""
        return [(jid, msg) for jid, msg in found
                if jid != statuses.STATUS_JID and not self.is_chat_locked(jid)
                and self._local_auto_transcription_for(jid)]

    def queue_untranscribed(self, found) -> int:
        """Queue them behind whatever arrives; how many were added."""
        return sum(
            self._submit_auto_transcription(jid, msg, backlog=True) == auto_queue.ACCEPTED
            for jid, msg in found)

    def untranscribed_waiting(self) -> int:
        queue = getattr(self, "_auto_transcription_queue", None)
        return queue.backlog_waiting() if queue is not None else 0

    def drop_untranscribed(self) -> None:
        queue = getattr(self, "_auto_transcription_queue", None)
        if queue is None:
            return
        for remote_jid, msg_id in queue.drop_backlog():
            self._forget_pending_transcription(remote_jid, msg_id)

    def _pending_transcriptions_get(self):
        store = getattr(self, "_pending_transcriptions", None)
        db = getattr(self, "db", None)
        if store is None and db is not None:
            store = self._pending_transcriptions = pending_store.PendingStore(db)
        return store

    def _forget_pending_transcription(self, remote_jid: str, msg_id: str) -> None:
        store = self._pending_transcriptions_get()
        if store is not None:
            store.remove(remote_jid, msg_id)

    def _keep_waiting_transcriptions(self) -> None:
        """Write down what was queued before "resume on next start" was ticked."""
        queue = getattr(self, "_auto_transcription_queue", None)
        store = self._pending_transcriptions_get()
        if queue is None or store is None:
            return
        for remote_jid, msg_id in queue.owed():
            if remote_jid != statuses.STATUS_JID:
                store.add(remote_jid, msg_id)

    def _resume_pending_transcriptions(self) -> None:
        """Queue again what was still owed when WinZapp closed (on connecting,
        and when Settings is applied)."""
        if not auto_queue.option_on(self.settings, auto_queue.SETTING_RESUME_PENDING):
            return
        store = self._pending_transcriptions_get()
        if store is None:
            return

        def _loaded(keys):
            # On the store's thread: the reads stay off the UI thread.
            # Counts only, never ids: without this a log cannot tell a resume
            # that found nothing from one that never ran.
            logging.info("[transcription] resuming %d pending transcription(s)", len(keys))
            for remote_jid, msg_id in keys:
                try:
                    msg = self.db.get_message_by_id(remote_jid, msg_id)
                except Exception as exc:
                    logging.warning("[transcription] reading a pending message failed: %s",
                                    type(exc).__name__)
                    continue
                if not auto_queue.eligible(msg, max_age=math.inf):
                    store.remove(remote_jid, msg_id)
                    continue
                # Behind what arrives from now on: these are older.
                wx.CallAfter(self._submit_auto_transcription, remote_jid, msg, True)

        store.load(_loaded)

    def _auto_transcription_first(self, item) -> bool:
        """Whether a queued run belongs to the conversation open now."""
        if not auto_queue.option_on(self.settings, auto_queue.SETTING_OPEN_CHAT_FIRST):
            return False
        panel = getattr(self, "conversations_panel", None)
        conversation = getattr(panel, "conversation", None)
        if not isinstance(conversation, dict):
            return False
        return self._chat_jids_equivalent(
            self._normalize_jid(conversation.get("remoteJid", "")),
            self._normalize_jid(item[0]))

    def _auto_process_caught_up(self, remote_jid: str, messages) -> None:
        """Messages a sync brought that the live event should have (after a
        sleep the socket is rebuilt after the sync fetched them): the same
        automatic handling as on arrival, on the wx thread. Each hook keeps
        its own rules, age (minus the sleep) included; a message the live
        event also brought is run once (the queue remembers it)."""
        for msg in messages or ():
            if not isinstance(msg, dict) or (msg.get("key") or {}).get("fromMe"):
                continue
            if msg.get("messageType") not in auto_queue.AUTO_TYPES + (
                    "imageMessage", "stickerMessage", "documentMessage"):
                continue
            self._maybe_auto_transcribe(remote_jid, msg)
            ai_media = getattr(self, "_maybe_auto_ai_media", None)
            if callable(ai_media):
                ai_media(remote_jid, msg)

    def _auto_transcription_queue_get(self):
        queue = getattr(self, "_auto_transcription_queue", None)
        if queue is None:
            queue = auto_queue.AutoTranscriptionQueue(
                self._run_auto_transcription, priority=self._auto_transcription_first,
                on_idle=self._auto_queue_idle)
            self._auto_transcription_queue = queue
        return queue

    # ── On the queue's worker thread ─────────────────────────────────────────

    def _run_auto_transcription(self, item):
        """One queued run, with what concerns the whole batch around it."""
        self._auto_batch_starting()
        answer = self._run_one_auto_transcription(item)
        if answer != auto_queue.LATER:
            self._auto_batch_get().finished_one()
        return answer

    def _run_one_auto_transcription(self, item):
        remote_jid, msg_id, msg = item
        if remote_jid == statuses.STATUS_JID:
            # A status update shares this queue (one transcription at a time)
            # and nothing else: its own setting, media and store.
            return self._run_status_auto_transcription(msg)
        try:
            # Checked again here: the queue holds several runs of minutes each,
            # and the chat may have been locked, or its box cleared, since.
            if self.is_chat_locked(remote_jid) or not self._local_auto_transcription_for(remote_jid):
                self._forget_pending_transcription(remote_jid, msg_id)
                return
        except Exception:
            return
        outcome = {}

        def _finished(result, error):
            outcome["result"] = result
            outcome["error"] = error

        stored_models_dir, references = self._auto_install_wide_models()
        run = message_run.MessageTranscription(
            msg,
            self.settings,
            self.key,
            data_path("voice_messages"),
            data_path("media"),
            stored_models_dir=stored_models_dir,
            ui_language=getattr(self.i18n, "language", ""),
            external_references=references,
            find_ffmpeg=self._find_api_ffmpeg,
            is_online=lambda: bool(getattr(self, "_wa_connected", False)),
            fetch_media=self._auto_fetch_media,
            on_finished=_finished,
            gpu_gate=self._auto_gpu_gate(),
        )
        with self._auto_transcription_lock_get():
            self._auto_transcription_current = run
        queue = getattr(self, "_auto_transcription_queue", None)
        if queue is not None and queue.stopped:
            # Quitting got here first: its cancel missed this run.
            run.cancel()
        try:
            run.start()
            run.join()
        finally:
            with self._auto_transcription_lock_get():
                self._auto_transcription_current = None
        error = outcome.get("error")
        result = outcome.get("result")
        if queue is not None and queue.stopped:
            return auto_queue.RETRY  # Quitting: still owed.
        if error is not None:
            resolution = getattr(run, "resolution", None)
            if self._auto_card_busy(error, resolution):
                return auto_queue.LATER
            self._auto_transcription_failed(error, resolution)
            code = getattr(error, "code", None)
            # A card or memory in use (a game) is about the moment: still owed.
            if (auto_queue.pauses_the_queue(error, resolution)
                    or auto_queue.nothing_fits_right_now(code, resolution)
                    or code in (transcription_errors.INSUFFICIENT_VRAM,
                                transcription_errors.INSUFFICIENT_RAM)
                    or not getattr(self, "_wa_connected", False)):
                return auto_queue.RETRY
            self._forget_pending_transcription(remote_jid, msg_id)
            return
        self._auto_pause_notices_get().forget()
        self._gpu_busy_said = False
        if result is None or result.is_empty:
            self._forget_pending_transcription(remote_jid, msg_id)
            return
        wx.CallAfter(self._store_auto_transcription, remote_jid, msg_id, result)

    # ── A batch: the model held, and what is said about it ──────────────────

    def _auto_batch_get(self):
        batch = getattr(self, "_auto_batch", None)
        if batch is None:
            batch = self._auto_batch = queue_batch.Batch()
        return batch

    def _auto_batch_starting(self) -> None:
        queue = getattr(self, "_auto_transcription_queue", None)
        if not hasattr(queue, "count"):
            return
        waiting = queue.count()
        batch = self._auto_batch_get()
        if auto_queue.option_on(self.settings, queue_batch.SETTING_HOLD_MODEL):
            batch.hold(residency.residency, waiting)
        else:
            batch.release(residency.residency)
        if auto_queue.option_on(self.settings, queue_batch.SETTING_ANNOUNCE):
            self._say_auto_batch(batch.starting(waiting))

    def _auto_queue_idle(self) -> None:
        queue = self._auto_transcription_queue_get()
        batch = self._auto_batch_get()
        batch.release(residency.residency)  # Give the memory back at once.
        said = batch.idle(queue.count())
        if auto_queue.option_on(self.settings, queue_batch.SETTING_ANNOUNCE):
            self._say_auto_batch(said)

    def _say_auto_batch(self, said) -> None:
        if said is None:
            return
        key, count = said
        wx.CallAfter(lambda: self.output(self.i18n.t(key).format(count=count)))

    def _auto_gpu_gate(self):
        chosen = gpu_gate.policy(self.settings)
        return lambda model_id, backend: gpu_gate.decide(chosen, model_id, backend)

    def _auto_card_busy(self, error, resolution) -> bool:
        """Whether to wait for the card and try this same one again. Says so
        once, until a run works again."""
        code = getattr(error, "code", None)
        short = (getattr(error, "card_busy", False)
                 or code == transcription_errors.INSUFFICIENT_VRAM
                 or auto_queue.nothing_fits_right_now(code, resolution))
        if not short or gpu_gate.policy(self.settings) != gpu_gate.WAIT:
            return False
        if not getattr(self, "_gpu_busy_said", False):
            self._gpu_busy_said = True
            logging.info("[transcription] the card is busy: automatic transcription waits")
            wx.CallAfter(lambda: self.output(self.i18n.t("transcription_auto_gpu_waiting")))
        return True

    def _auto_transcription_lock_get(self):
        lock = getattr(self, "_auto_transcription_lock", None)
        if lock is None:
            lock = self._auto_transcription_lock = threading.Lock()
        return lock

    def stop_transcription_runs(self, timeout=_SHUTDOWN_JOIN_SECONDS) -> None:
        """At shutdown: stop the automatic queue and a bulk run, and cancel the
        transcription each one is running.

        A cancelled run kills its ffmpeg or whisper-cli child and deletes the
        decrypted copy of the audio it made; the process exits right after
        teardown, so without this the child is orphaned and the plaintext
        stays in %TEMP% until a later launch sweeps it. Waits at most
        `timeout` seconds in all.
        """
        running = []
        stop_ai = getattr(self, "stop_auto_ai_media", None)
        if callable(stop_ai):
            stop_ai()
        queue = getattr(self, "_auto_transcription_queue", None)
        if queue is not None:
            queue.stop()
            with self._auto_transcription_lock_get():
                current = getattr(self, "_auto_transcription_current", None)
            if current is not None:
                current.cancel()
                running.append(current)
        store = getattr(self, "_pending_transcriptions", None)
        if store is not None:
            # Before the database closes.
            store.flush(float(timeout))
        panel = getattr(self, "conversations_panel", None)
        cancel_bulk = getattr(panel, "_cancel_bulk_transcription_now", None)
        if callable(cancel_bulk):
            current = cancel_bulk()
            if current is not None:
                running.append(current)
        cancel_dictation = getattr(panel, "_cancel_dictation_now", None)
        if callable(cancel_dictation):
            current = cancel_dictation()
            if current is not None:
                running.append(current)
        cancel_summary = getattr(panel, "_cancel_summary_voice_now", None)
        if callable(cancel_summary):
            current = cancel_summary()
            if current is not None:
                running.append(current)
        # A run started by hand with no progress window (ui/transcription_flow.py),
        # and the inline ones waiting for it, which must not start once it ends.
        waiting = getattr(self, "_waiting_transcriptions", None)
        if waiting is not None:
            waiting.clear()
        background = getattr(self, "_background_transcription", None)
        if background is not None:
            current = background.cancel_background()
            if current is not None:
                running.append(current)
        deadline = time.monotonic() + float(timeout)
        for run in running:
            try:
                run.join(max(0.0, deadline - time.monotonic()))
            except Exception as exc:
                logging.info("[transcription] waiting for a cancelled run failed: %s",
                             type(exc).__name__)

    def _auto_install_wide_models(self):
        """(stored models folder, external references or None), as the manual
        flow reads them (ui/transcription_flow.py _install_wide_models)."""
        app_settings = getattr(self, "_app_settings", None)
        try:
            stored_models_dir = transcription_preferences.stored_models_dir(app_settings)
        except LockTimeout:
            return "", None
        references, known = external_models.read_references(app_settings)
        return stored_models_dir, references if known else None

    def _auto_fetch_media(self, msg, media_path) -> bool:
        """Make the audio available on disk; whether it is."""
        will_be_fetched = (
            auto_download_enabled(self.settings) and auto_download_allows(self.settings, msg)
        )
        if will_be_fetched:
            deadline = time.monotonic() + _DOWNLOAD_WAIT_SECONDS
            while time.monotonic() < deadline:
                if is_usable_cache_file(media_path):
                    return True
                if not getattr(self, "_wa_connected", False):
                    break
                time.sleep(_DOWNLOAD_POLL_SECONDS)
        try:
            if msg.get("messageType") == "audioMessage":
                self.handle_audio_message(msg)
            else:
                self.handle_media_message(msg)
        except Exception as exc:
            logging.info("[transcription] an automatic download raised: %s",
                         type(exc).__name__)
        return is_usable_cache_file(media_path)

    def _auto_transcription_failed(self, error, resolution=None) -> None:
        """A run that did not produce text: log the code; pause on a setup
        fault, and say so the first time that fault is met."""
        code = getattr(error, "code", "")
        none_reason = getattr(resolution, "model_none_reason", None)
        logging.info("[transcription] automatic transcription ended without text: %s%s",
                     code, f" ({none_reason})" if none_reason else "")
        if not auto_queue.pauses_the_queue(error, resolution):
            return
        self._auto_transcription_queue_get().pause()
        first = self._auto_pause_notices_get().first(code)
        logging.info("[transcription] automatic transcription paused: %s, %s", code,
                     "said" if first else "already said")
        if first:
            wx.CallAfter(self._say_auto_transcription_paused, code, resolution)

    def _auto_pause_notices_get(self):
        notices = getattr(self, "_auto_pause_notices", None)
        if notices is None:
            notices = self._auto_pause_notices = auto_queue.PauseNotices()
        return notices

    def transcription_settings_applied(self) -> None:
        """Settings was applied: what paused the queue may have been fixed
        there, so the next message tries again, and is told about if not."""
        queue = getattr(self, "_auto_transcription_queue", None)
        if queue is not None:
            queue.resume()
        self._auto_pause_notices_get().forget()
        if auto_queue.option_on(self.settings, auto_queue.SETTING_RESUME_PENDING):
            self._keep_waiting_transcriptions()
            self._resume_pending_transcriptions()
        else:
            store = self._pending_transcriptions_get()
            if store is not None:
                store.clear()

    # ── Back on the wx thread ────────────────────────────────────────────────

    def _say_auto_transcription_paused(self, code="", resolution=None) -> None:
        self.output(self.i18n.t("transcription_auto_paused").format(
            reason=self._auto_pause_reason(code, resolution)))

    def _auto_pause_reason(self, code, resolution) -> str:
        """What is wrong, in the sentence a run made by hand gives for it."""
        if code in transcription_flow.SETTINGS_OFFER_CODES:
            key = transcription_flow.model_problem_i18n_key(code, resolution, self.settings)
        else:
            key = transcription_errors.error_i18n_key(code)
        return self.i18n.t(key).format(**transcription_errors.error_i18n_values(code))

    def _store_auto_transcription(self, remote_jid: str, msg_id: str, result) -> None:
        """Keep *result* as the inline transcription of the message and redraw its row."""
        if not self._local_auto_transcription_for(remote_jid):
            return
        self._forget_pending_transcription(remote_jid, msg_id)
        current = stored_transcription.find_record(
            self._transcription_copies(remote_jid, msg_id), msg_id)
        if current is None:
            # A resumed message may be older than the page held in memory.
            self._store_unloaded_auto_transcription(remote_jid, msg_id, result)
            return
        if stored_transcription.has_decision(current, False):
            # The user got there first (a manual run, or a deletion): their
            # decision stands. A description already kept (an AI one of the
            # picture) is not about the sound.
            return
        previous = current.get(stored_transcription.TRANSCRIPTION_KEY)
        value = stored_transcription.with_result(previous, stored_transcription.record_from_result(
            result, stored_transcription.next_decision_time(time.time(), previous), inline=True))
        try:
            answer = self.store_message_transcription(remote_jid, msg_id, value)
        except Exception as exc:
            logging.warning("[transcription] storing an automatic transcription failed: %s",
                            type(exc).__name__)
            return
        if answer != stored_transcription.SAVE_STORED:
            return
        if self.is_chat_hidden_by_vault(remote_jid):
            return
        panel = getattr(self, "conversations_panel", None)
        conversation = getattr(panel, "conversation", None)
        if (isinstance(conversation, dict)
                and self._normalize_jid(conversation.get("remoteJid", ""))
                == self._normalize_jid(remote_jid)):
            repaint = getattr(panel, "_repaint_or_repopulate", None)
            if callable(repaint):
                try:
                    repaint([msg_id])
                except Exception as exc:
                    logging.warning("[transcription] repainting an automatic transcription "
                                    "failed: %s", type(exc).__name__)
        maybe_voice = getattr(panel, "_maybe_auto_translate_voice", None)
        if callable(maybe_voice):
            try:
                maybe_voice(remote_jid, current, result)
            except Exception as exc:
                logging.warning("[transcription] queueing automatic voice translation failed: %s",
                                type(exc).__name__)

    def _store_unloaded_auto_transcription(self, remote_jid, msg_id, result) -> None:
        """Keep the text of a message that only the database holds."""
        db = getattr(self, "db", None)
        if db is None:
            return
        try:
            record = db.get_message_by_id(remote_jid, msg_id)
            if not record or stored_transcription.has_decision(record, False):
                return
            value = stored_transcription.with_result(
                record.get(stored_transcription.TRANSCRIPTION_KEY),
                stored_transcription.record_from_result(result, time.time(), inline=True))
            if stored_transcription.may_cache(self.settings, value):
                db.set_message_transcription(
                    self._transcription_storage_jids(remote_jid), msg_id, value)
        except Exception as exc:
            logging.warning("[transcription] storing an automatic transcription failed: %s",
                            type(exc).__name__)
