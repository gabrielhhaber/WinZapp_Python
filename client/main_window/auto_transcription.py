"""AutoTranscriptionMixin — part of MainWindow (see main_window/__init__.py).

Transcribes received voice messages and videos on arrival and keeps the text
in the message's line, when Settings > Local transcription > "Automatically transcribe
received voice messages" is on (off by default). Which messages qualify and the
serial queue are core/transcription/auto_queue.py; this is the glue to
MainWindow: the arrival hook, building the run, and storing the result. What
enters the queue and what is kept of it is auto_transcription_queue.py.

* **Never a window, never a sound, never speech** for a message: the text shows
  up in the row (the open conversation repaints it) like an inline
  transcription made by hand. The only sentence spoken is the notice that
  the queue was paused because local transcription is not set up: once for
  each fault, with the reason a run made by hand would give, and not again
  until a run works or the settings are applied (auto_queue.PauseNotices);
  and, once too, that the queue waits for a busy graphics card. The progress
  of a long queue is said only when the user ticked it (queue_batch.py).
* **Locked chats are skipped** (vault or phone lock): a text nobody asked for
  must not be produced for a conversation the user keeps hidden.
* The audio is fetched the way a manual run does (``handle_audio_message``);
  when WinZapp's own auto-download is about to fetch it, the run waits a short
  while for that download instead of starting a second one.
* Nothing is logged about a message: counts and error codes only.
"""

import logging
import threading
import time

import wx

from app_paths import data_path
from core.media_save import is_usable_cache_file
from core.transcription import (
    audio_prep,
    auto_queue,
    errors as transcription_errors,
    external_models,
    message_run,
    preferences as transcription_preferences,
    statuses,
    stored as stored_transcription,
)
from coord_locks import LockTimeout
from core import conversation_auto_ai
from core.utils import auto_download_allows, auto_download_enabled
from main_window.message_rules import MediaExpiredError
from main_window.auto_transcription_queue import _OFFLINE_SECONDS, AutoTranscriptionQueueMixin
from ui import transcription_flow

#: How long a run waits for the download already under way before fetching itself.
_DOWNLOAD_WAIT_SECONDS = 45.0
_DOWNLOAD_POLL_SECONDS = 1.0
#: How long quitting waits for the runs it cancelled to clean up after themselves.
_SHUTDOWN_JOIN_SECONDS = 2.0


class AutoTranscriptionMixin(AutoTranscriptionQueueMixin):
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
            if auto_queue.eligible(
                    msg, max_age=auto_queue.local_max_age_seconds(self.settings)) \
                    and self._auto_transcription_wanted_in(remote_jid):
                self._submit_auto_transcription(remote_jid, msg)
        except Exception as exc:
            # Whatever this does must never cost the arrival of a message; and
            # when it cannot tell whether the chat is locked, it leaves it alone.
            logging.warning("[transcription] could not queue an automatic transcription: %s",
                            type(exc).__name__)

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

    # ── On the queue's worker thread ─────────────────────────────────────────

    def _run_one_auto_transcription(self, item):
        """Transcribe one queued message; what the queue is told (auto_queue)."""
        remote_jid, msg_id, msg, arrived = item
        if remote_jid == statuses.STATUS_JID:
            # A status update shares this queue (one transcription at a time)
            # and nothing else: its own setting, media and store.
            return self._run_status_auto_transcription(msg)
        try:
            # Checked again here: the queue holds several runs of minutes each,
            # and the chat may have been locked, or its box cleared, since.
            if self._auto_transcription_wanted_in(remote_jid):
                msg, answer = self._auto_message_now(remote_jid, msg_id, msg, arrived)
            else:
                msg, answer = None, auto_queue.SKIPPED
        except Exception as exc:
            logging.warning("[transcription] a queued message could not be checked: %s",
                            type(exc).__name__)
            return auto_queue.RETRY
        if msg is None:
            if answer == auto_queue.SKIPPED:
                self._forget_pending_transcription(remote_jid, msg_id)
            return answer
        # The automatic download is waited for only by what has just arrived:
        # nobody started one for an old message, and each stood 45 s idle.
        wait = 0.0 if arrived is None else max(
            0.0, arrived + _DOWNLOAD_WAIT_SECONDS - time.monotonic())
        answer, result = self._auto_run(
            msg, data_path("voice_messages"), data_path("media"),
            lambda wanted, path: self._auto_fetch_media(wanted, path, wait))
        if result is not None:
            wx.CallAfter(self._store_auto_transcription, remote_jid, msg_id, result)
        elif answer is None:
            # No speech in it, or a failure of this message alone.
            self._forget_pending_transcription(remote_jid, msg_id)
        return answer

    def _auto_run(self, msg, voice_dir, media_dir, fetch_media):
        """One automatic run, of a message or a status, start to end:
        (what the queue is told, the result when there is text)."""
        outcome = {}

        def _finished(result, error):
            outcome["result"] = result
            outcome["error"] = error

        stored_models_dir, references = self._auto_install_wide_models()
        run = message_run.MessageTranscription(
            msg,
            self.settings,
            self.key,
            voice_dir,
            media_dir,
            stored_models_dir=stored_models_dir,
            ui_language=getattr(self.i18n, "language", ""),
            external_references=references,
            find_ffmpeg=self._find_api_ffmpeg,
            is_online=lambda: bool(getattr(self, "_wa_connected", False)),
            fetch_media=fetch_media,
            on_finished=_finished,
            gpu_gate=self._auto_gpu_gate(),
        )
        with self._auto_transcription_lock_get():
            self._auto_transcription_current = run
        queue = self._auto_transcription_queue_get()
        if queue.stopped:
            # Quitting got here first: its cancel missed this run.
            run.cancel()
        try:
            run.start()
            run.join()
        finally:
            with self._auto_transcription_lock_get():
                self._auto_transcription_current = None
            # A run that failed on the card hands its converted audio over for
            # a second try on the processor. Nobody offers one here, and a
            # retry converts again: decrypted audio stayed in %TEMP%.
            audio_prep.discard(getattr(run, "prepared_handover", None))
        if queue.stopped:
            return auto_queue.LATER, None  # Quitting: still owed.
        error = outcome.get("error")
        if error is not None:
            return self._auto_run_failed(
                error, getattr(run, "resolution", None),
                offline=getattr(run, "media_status", None) == message_run.MEDIA_OFFLINE), None
        self._auto_pause_notices_get().forget()
        self._gpu_busy_said = False
        result = outcome.get("result")
        return None, None if result is None or result.is_empty else result

    def _auto_run_failed(self, error, resolution, offline=False):
        """What the queue is told about a run that ended with *error*."""
        if getattr(error, "card_busy", False):
            # Only the gate's own answer (gpu_gate): a load that failed on the
            # card, or no model fitting at all, may never get better.
            self._auto_card_is_busy()
            return auto_queue.LATER
        self._auto_transcription_failed(error, resolution)
        if auto_queue.pauses_the_queue(error, resolution):
            return auto_queue.LATER
        if offline or not getattr(self, "_wa_connected", False):
            # Most likely the audio could not be fetched; judged when it can.
            queue = self._auto_transcription_queue_get()
            queue.defer(_OFFLINE_SECONDS)
            if getattr(self, "_wa_connected", False):
                # Back before the wait began: its wake found nothing to wake.
                queue.wake()
            return auto_queue.LATER
        code = getattr(error, "code", None)
        if (code in (transcription_errors.INSUFFICIENT_VRAM,
                     transcription_errors.INSUFFICIENT_RAM)
                or auto_queue.nothing_fits_right_now(code, resolution)):
            return auto_queue.RETRY
        return None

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
        deadline = time.monotonic() + float(timeout)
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
            # Before the database closes, and within the same time as the
            # runs. Only additions matter here, and they are written at once.
            store.flush(max(0.0, deadline - time.monotonic()))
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

    def _auto_fetch_media(self, msg, media_path, wait=None) -> bool:
        """Make the audio available on disk, giving an automatic download
        `wait` seconds (_DOWNLOAD_WAIT_SECONDS) to do it first; whether it is."""
        if self.is_media_cleaned((msg.get("key") or {}).get("id", "")):
            # Removed by the cleanup, and refused aloud for each message asked
            # for by hand; nobody asked for this one.
            return False
        will_be_fetched = (
            auto_download_enabled(self.settings) and auto_download_allows(self.settings, msg)
        )
        if will_be_fetched:
            deadline = time.monotonic() + (_DOWNLOAD_WAIT_SECONDS if wait is None else wait)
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
        except MediaExpiredError:
            # As the background downloads do: not asked for again, and not
            # offered again by the button for old audio.
            self._media_failed_ids[(msg.get("key") or {}).get("id", "")] = time.time()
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
            self._forget_pending_transcription(remote_jid, msg_id)
            return
        chat_jid = self._auto_chat_jid(remote_jid)
        current = stored_transcription.find_record(
            self._transcription_copies(chat_jid, msg_id), msg_id)
        if current is None:
            # Older than the page held in memory (resumed, or asked for with
            # the button), or gone.
            self._store_unloaded_auto_transcription(remote_jid, msg_id, result)
            return
        if stored_transcription.has_decision(current, False):
            # The user got there first (a manual run, or a deletion): their
            # decision stands. A description already kept (an AI one of the
            # picture) is not about the sound.
            self._forget_pending_transcription(remote_jid, msg_id)
            return
        previous = current.get(stored_transcription.TRANSCRIPTION_KEY)
        value = stored_transcription.with_result(previous, stored_transcription.record_from_result(
            result, stored_transcription.next_decision_time(time.time(), previous), inline=True))
        try:
            answer = self.store_message_transcription(chat_jid, msg_id, value)
        except Exception as exc:
            logging.warning("[transcription] storing an automatic transcription failed: %s",
                            type(exc).__name__)
            return
        if answer != stored_transcription.SAVE_STORED:
            self._forget_pending_transcription(remote_jid, msg_id)
            return
        self._forget_once_stored(remote_jid, msg_id)
        self._repaint_auto_transcription(chat_jid, msg_id)
        panel = getattr(self, "conversations_panel", None)
        maybe_voice = getattr(panel, "_maybe_auto_translate_voice", None)
        if callable(maybe_voice) and not self.is_chat_hidden_by_vault(chat_jid):
            try:
                maybe_voice(chat_jid, current, result)
            except Exception as exc:
                logging.warning("[transcription] queueing automatic voice translation failed: %s",
                                type(exc).__name__)

    def _repaint_auto_transcription(self, remote_jid: str, msg_id: str) -> None:
        """Redraw the message's row if its conversation is the open one."""
        if self.is_chat_hidden_by_vault(remote_jid):
            return
        panel = getattr(self, "conversations_panel", None)
        if self._auto_chat_is_open(remote_jid):
            rows = getattr(panel, "_sorted_messages", None)
            if rows is not None and not any(
                    isinstance(row, dict) and (row.get("key") or {}).get("id") == msg_id
                    for row in rows):
                # In memory but not among the rows: nothing to redraw, and the
                # repaint would rebuild the whole list looking for it.
                return
            repaint = getattr(panel, "_repaint_or_repopulate", None)
            if callable(repaint):
                try:
                    repaint([msg_id])
                except Exception as exc:
                    logging.warning("[transcription] repainting an automatic transcription "
                                    "failed: %s", type(exc).__name__)

    def _forget_once_stored(self, remote_jid: str, msg_id: str) -> None:
        """Take the message off the list kept for the next start once its text
        is on disk: behind the write, on the same one-thread queue. A write
        that failed leaves it there, to be transcribed again."""
        store = getattr(self, "_pending_transcriptions", None)
        if store is None:
            return
        db, jids = self.db, self._auto_storage_jids(remote_jid)

        def _check():
            try:
                records = [r for r in (db.get_message_by_id(jid, msg_id) for jid in jids) if r]
                if not records or any(
                        stored_transcription.has_decision(r, False) for r in records):
                    store.remove(remote_jid, msg_id)
            except Exception as exc:
                logging.warning("[transcription] checking a stored text failed: %s",
                                type(exc).__name__)

        self._transcription_write_queue.submit(_check)

    def _store_unloaded_auto_transcription(self, remote_jid: str, msg_id: str, result) -> None:
        """Keep the text of a message that only the database holds. All of it
        on the transcription write queue: the UI thread never waits for a busy
        database, and saves and deletes keep the order they were decided in."""
        db = getattr(self, "db", None)
        if db is None:
            return
        jids = self._auto_storage_jids(remote_jid)

        def _write():
            try:
                records = [r for r in (db.get_message_by_id(jid, msg_id) for jid in jids) if r]
                if records and not any(
                        stored_transcription.has_decision(r, False)
                        or stored_transcription.is_withdrawn(r) for r in records):
                    previous = records[0].get(stored_transcription.TRANSCRIPTION_KEY)
                    value = stored_transcription.with_result(
                        previous, stored_transcription.record_from_result(
                            result, stored_transcription.next_decision_time(
                                time.time(), previous), inline=True))
                    if stored_transcription.may_cache(self.settings, value):
                        db.set_message_transcription(jids, msg_id, value)
                        wx.CallAfter(self._show_late_auto_transcription,
                                     remote_jid, msg_id, value)
                self._forget_pending_transcription(remote_jid, msg_id)
            except Exception as exc:
                logging.warning("[transcription] storing an automatic transcription failed: %s",
                                type(exc).__name__)

        self._transcription_write_queue.submit(_write)

    def _show_late_auto_transcription(self, remote_jid: str, msg_id: str, value) -> None:
        """The conversation may have been opened, or its older messages loaded,
        while the text was being written: give it to those copies too."""
        chat_jid = self._auto_chat_jid(remote_jid)
        copies = self._transcription_copies(chat_jid, msg_id)
        current = stored_transcription.find_record(copies, msg_id)
        if (current is None or stored_transcription.is_withdrawn(current)
                or stored_transcription.has_decision(current, False)):
            return
        stored_transcription.set_on_copies(copies, msg_id, value)
        self._repaint_auto_transcription(chat_jid, msg_id)
