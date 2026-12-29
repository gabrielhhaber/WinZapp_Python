"""AudioPlaybackMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

Moved verbatim out of ui/conversations.py. Methods run with ``self`` bound to
the ConversationsPanel instance, so every attribute set in
ConversationsPanel.__init__/init_UI is available here.
"""

import functools
import logging
import os
import sound_lib.stream as sl_stream
import threading
import time
import wx
from core import media_failure
from sound_lib.effects import Tempo
from app_paths import data_path
from core.utils import (
    is_voice_message,
)
from core.audio_prepare import (
    Cancelled, audio_executor, convert_after_failed_open, discard_prepared, prepare_audio)
from core.media_link import SavedCopyMissing
from core.media_save import has_cache_entry, is_usable_cache_file
from core import playback_controls
from main_window.exit_silence import exit_requested
from core.end_signal import EndSignal, close_signal
from core.playback_state import finish_verdict, playback_ended, playback_status
from core.locale_format import speed_text
from core.message_ids import bare_id
from core.reply_audio import reply_audio
from core.spoken_duration import spoken_progress
from ui.conversation_panel.audio_seek import take_start_position



#: BASS error codes that mean "there is no output device to play on": 3 no
#: driver, 8 BASS_Init was not (successfully) called, 23 the device is not
#: available.
_OUTPUT_DEVICE_ERRORS = (3, 8, 23)


def _is_output_device_error(error) -> bool:
    """Whether a sound_lib BassError ("8, BASS_Init has not been successfully
    called") is about the output device rather than about the file."""
    text = str(error).strip()
    head = text.split(",", 1)[0].strip()
    if head.isdigit():
        return int(head) in _OUTPUT_DEVICE_ERRORS
    return "BASS_Init" in text


def pause_voice_for_recording(panel):
    """Pause a playing voice note and cancel any voice playback already queued."""
    settings = getattr(panel.main_window, "settings", None) or {}
    if not settings.get("user_interface", {}).get("pause_voice_on_record", True):
        return
    # Downloads and chain callbacks that predate this recording may finish later.
    panel._voice_playback_epoch = getattr(panel, "_voice_playback_epoch", 0) + 1
    if getattr(panel, "_is_in_audio_chain", False):
        panel._cancel_pending_chain_timers()
        panel._is_in_audio_chain = False
        panel._release_chain_held_repaints()
    if getattr(panel, "_current_audio_is_voice", False) and panel._is_audio_playing:
        panel.toggle_current_audio_playback(pause_only=True)


def answer_as_buffer_key(main_window, func, *args, **kwargs):
    """Run *func* as a virtual buffer key's answer: what it says is heard
    from the other program the key was pressed in. For the playback that a
    buffer key started and that finishes later (after a download), when the
    key itself has already returned."""
    before = getattr(main_window, "_virtual_buffer_answering", False)
    main_window._virtual_buffer_answering = True
    try:
        return func(*args, **kwargs)
    finally:
        main_window._virtual_buffer_answering = before


def _run(func, *args, **kwargs):
    return func(*args, **kwargs)


def end_marks_played(msg) -> bool:
    """Whether hearing *msg* to the end marks it played, with a receipt to its
    sender. A sticker's sound and the audio of a spoken Muse reply play under the
    id of a message that is no voice message: their end sends nothing."""
    return msg.get("messageType") != "stickerMessage" and not reply_audio(msg)


def audio_in_open_chat(panel) -> bool:
    """Is the loaded audio from the conversation on screen? Audio keeps
    playing across a chat switch, its controls stay with its own chat. An
    unknown chat on either side counts as yes (nothing tells them apart)."""
    playing = getattr(panel, "_audio_conv_jid", "") or ""
    conversation = getattr(panel, "conversation", None) or {}
    open_jid = conversation.get("remoteJid", "") if isinstance(conversation, dict) else ""
    return not playing or not open_jid or playing == open_jid


def status_bar_changed(panel):
    """The state the status bar shows from has changed: repaint it now, so
    NVDA+End never reads what the next one-second tick would have fixed. A
    repaint only (no recount of the chats), merged with any already queued."""
    request = getattr(getattr(panel, "main_window", None), "request_status_bar_repaint", None)
    if callable(request):
        request()


def stop_idle_tick(panel):
    """No video moves any more: stop the 30 ms tick, which would only wake the
    window's thread, unless a voice message is playing. This one timer also detects
    its end; a paused one starts the tick again when it resumes."""
    if panel._audio_stream is None or not panel._is_audio_playing:
        panel._audio_timer.Stop()


class AudioPlaybackMixin:
    """Playing voice/audio messages: play/pause, chaining, speed, seek and the
    audio controls.
    """

    # ── Audio / video playback ──────────────────────────────────────────────

    def toggle_current_audio_playback(self, *, pause_only=False):
        """Ctrl+Alt+Shift+P: pause/resume whatever voice or audio message is
        currently loaded, without needing a specific message/row — unlike
        _toggle_playback(), which always needs one to know what to switch
        TO. A no-op when nothing is loaded (nothing paused, nothing to
        resume)."""
        if self._current_audio_id is None or self._audio_stream is None:
            return
        _ctrl = self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
        if self._is_audio_playing:
            try:
                _ctrl.pause()
            except Exception:
                # The stream is dead (e.g. the output device was switched in
                # Settings while this was playing — BASS_Free()/BASS_Init()
                # during that switch invalidates it), not "already paused".
                # Reopen fresh rather than leaving _is_audio_playing=False
                # pointed at a channel that will also fail the next play().
                if not pause_only and self._recover_audio_stream_after_device_switch():
                    self._is_audio_playing = True
                    self._audio_timer.Start(30)
                    status_bar_changed(self)
                    self._show_audio_controls_if_focused()
                else:
                    self._stop_audio()
                return
            self._is_audio_playing = False
            self._audio_timer.Stop()
            status_bar_changed(self)
            # Same as the pause in _toggle_playback(): a paused sequence moves
            # no focus, so nothing it parked has a reason to stay unwritten.
            self._release_chain_held_repaints()
            self._show_audio_controls_if_focused()
        elif not pause_only:
            try:
                _ctrl.play()
            except Exception:
                if self._recover_audio_stream_after_device_switch():
                    self._is_audio_playing = True
                    self._audio_timer.Start(30)
                    status_bar_changed(self)
                    self._show_audio_controls_if_focused()
                else:
                    self._stop_audio()
                return
            self._is_audio_playing = True
            self._audio_timer.Start(30)
            status_bar_changed(self)
            self._show_audio_controls_if_focused()

    def _toggle_playback(self, msg_id, duration_seconds, msg, file_path, audio_ext):
        """
        Generic play/pause toggle for both audio messages (voice_messages/)
        and video messages (media/).
        """
        # A newer request replaces a "Listen from here" still waiting.
        self._audio_start_at = None
        if isinstance(msg, dict) and msg.get("soundSticker"):
            # The row the user activated. A sticker's sound is short and
            # its row is a channel post more often than not: between Enter
            # and the download finishing, a channel rebuild can move the
            # list's focused item (or fire a transient focus event on
            # another row), so deciding the controls purely by
            # _focused_msg_id() at play time left the sound playing with
            # no speed button or duration bar beside it -- never, while a
            # voice note in a quiet chat always showed them. The anchor
            # remembers the activation; navigating to another row clears
            # it (_on_message_focused), stopping clears it (_stop_audio).
            self._audio_controls_anchor_id = msg_id
        # Same item: toggle play / pause
        if msg_id == self._current_audio_id and self._audio_stream is not None:
            _ctrl = self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
            if self._is_audio_playing:
                try:
                    _ctrl.pause()
                except Exception:
                    # Distinguish "not playing yet" (BASS's own report if the
                    # user switches messages faster than the backend updates
                    # state — harmless) from a genuinely dead channel (the
                    # output device was switched in Settings while this was
                    # playing, which frees + reinits BASS and invalidates
                    # every stream that existed before it). The latter must
                    # reopen fresh, or the next play() attempt on the same
                    # dead object fails too — reported live as "doesn't play
                    # the first time after switching output device, only the
                    # second".
                    if self._recover_audio_stream_after_device_switch():
                        self._is_audio_playing = True
                        self._audio_timer.Start(30)
                        status_bar_changed(self)
                        self._show_audio_controls_if_focused(msg_id)
                    else:
                        self._stop_audio()
                    return
                self._is_audio_playing = False
                self._audio_timer.Stop()
                # A paused sequence moves no focus and plays nothing a row
                # read aloud could talk over: what it parked is written now
                # instead of staying stale for as long as the pause lasts. The
                # next voice note to end arms the hold again.
                self._release_chain_held_repaints()
            else:
                try:
                    _ctrl.play()
                except Exception:
                    if self._recover_audio_stream_after_device_switch():
                        self._is_audio_playing = True
                        self._audio_timer.Start(30)
                        status_bar_changed(self)
                        self._show_audio_controls_if_focused(msg_id)
                    else:
                        self._stop_audio()
                    return
                self._is_audio_playing = True
                self._audio_timer.Start(30)
            status_bar_changed(self)
            # Pause and resume alike: the controls belong beside the focused
            # row for as long as its sound is loaded, sticker or voice.
            self._show_audio_controls_if_focused(msg_id)
            return

        if msg_id == getattr(self, "_audio_preparing_id", None):
            return      # this one is already on its way: never start it twice

        # Save position of the outgoing audio before the stream is destroyed so
        # the user can resume it later if they come back to that message.
        if self._current_audio_id is not None and self._audio_stream is not None:
            try:
                _ctrl = self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
                pos   = _ctrl.get_position()
                total = _ctrl.get_length()
                if 0 < pos < total:
                    self._audio_positions[self._current_audio_id] = pos
            except Exception:
                pass
        self._stop_audio()
        if isinstance(msg, dict) and msg.get("soundSticker"):
            self._audio_controls_anchor_id = msg_id

        voice_epoch = getattr(self, "_voice_playback_epoch", 0) if is_voice_message(msg) else None
        # Only the local cache is asked here. A link to a Save As copy that is
        # gone is found out by the worker, which then downloads (*msg*).
        if has_cache_entry(file_path):
            self._play_audio(msg_id, duration_seconds, file_path, audio_ext,
                             voice_epoch=voice_epoch, msg=msg)
        else:
            self._download_then_play(msg_id, duration_seconds, msg, file_path, audio_ext, voice_epoch)

    def _download_then_play(self, msg_id, duration_seconds, msg, file_path, audio_ext, voice_epoch):
        """Window thread: fetch the file of *msg* on a worker, then play it."""
        if not getattr(self.main_window, "_wa_connected", False):
            # Attempting the HTTP call while disconnected/still-connecting
            # just burns the request timeout for a guaranteed failure —
            # refuse up front with a message that tells the user why,
            # instead of "baixando..." followed by a generic failure a
            # minute later.
            self.main_window.output(self.main_window.i18n.t("media_download_offline"))
            return
        if not hasattr(self, "_downloading_audio_ids"):
            self._downloading_audio_ids = set()

        # A sticker's sound is tiny and lands in a blink: announcing
        # "Baixando..." on every Enter only talked over the sticker
        # itself, reported live. Voice/audio keep the announcement,
        # and a failed sticker download still announces below.
        sticker = isinstance(msg, dict) and bool(msg.get("soundSticker"))
        if msg_id in self._downloading_audio_ids:
            if not sticker:
                self.main_window.output(self.main_window.i18n.t("downloading"))
            return

        logging.info(f"[UI Audio Playback] File not found local, launching download thread. file_path={file_path}")
        if not sticker:
            self.main_window.output(self.main_window.i18n.t("downloading"))
        self._downloading_audio_ids.add(msg_id)
        # Pressed as a virtual buffer key: "failed" must reach the other
        # program as "downloading" did, though the key has returned by then.
        if getattr(self.main_window, "_virtual_buffer_answering", False):
            deliver = functools.partial(answer_as_buffer_key, self.main_window)
        else:
            deliver = _run

        def _download_and_play():
            try:
                msg_type = msg.get("messageType", "") if msg else ""
                try:
                    if msg_type == "audioMessage":
                        if msg is not None:
                            logging.info(f"[UI Audio Playback] Calling handle_audio_message for {msg_id}")
                            self.main_window.handle_audio_message(msg)
                    else:
                        if msg is not None:
                            logging.info(f"[UI Audio Playback] Calling handle_media_message for {msg_id}")
                            self.main_window.handle_media_message(msg)
                except Exception as e:
                    logging.warning(
                        "[_download_and_play] download failed for %s: %s", msg_id, e,
                        exc_info=True,
                    )
                # Only play if the file was actually downloaded (non-empty)
                exists = is_usable_cache_file(file_path)
                size = os.path.getsize(file_path) if exists else 0
                logging.info(f"[UI Audio Playback] Finished download try. exists={exists}, size={size}")
                if exists and size > 16:
                    wx.CallAfter(
                        deliver, self._play_audio, msg_id, duration_seconds, file_path, audio_ext,
                        voice_epoch=voice_epoch,
                    )
                else:
                    # Download silently failed (timeout, expired CDN link,
                    # WPPConnect error) — the user's last feedback was
                    # "baixando..." with no follow-up; tell them it failed
                    # instead of leaving that as the final word.
                    wx.CallAfter(
                        deliver, self.main_window.output,
                        self.main_window.i18n.t(media_failure.failure_key(msg)),
                    )
            finally:
                self._downloading_audio_ids.discard(msg_id)

        threading.Thread(target=_download_and_play, daemon=True, name="audio_playback-download_and_play").start()

    def _open_audio_stream_from_temp_file(self):
        """Open a fresh BASS stream on the already-decrypted
        self._audio_temp_file, wrapped in Tempo FX (enables speed control).

        A decoded stream (BASS_STREAM_DECODE) cannot be played directly; it
        must be wrapped by a BASS FX processor such as Tempo. If the FX
        plugin is unavailable, falls back to a plain stream without the
        effect. A method rather than a local closure inside _play_audio() so
        the toggle-play recovery paths (_toggle_playback(),
        toggle_current_audio_playback()) can reopen a fresh stream too — an
        output device switch (Settings) frees + reinits BASS, invalidating
        whatever stream/Tempo control was already loaded, and resuming that
        SAME dead object on the next play() always failed silently: only
        _play_audio() (a brand new message) reopened a fresh stream, so
        toggling play/pause on the message that was already loaded when the
        device switch happened never recovered — reported live as "doesn't
        play the first time after switching output device, only the
        second" (the second attempt worked only once _current_audio_id had
        been reset by some other path, landing back on _play_audio()).
        """
        try:
            s = sl_stream.FileStream(file=self._audio_temp_file, decode=True)
            tempo = Tempo(s)
            _speed = self._audio_speed_steps[self._audio_speed_index]
            tempo.tempo = self._audio_tempo_map.get(_speed, 0)
            close_signal(getattr(self, "_audio_end_signal", None))
            self._audio_end_signal = EndSignal(tempo.handle)
            self._audio_end_wait_since = None       # a new channel starts a new wait
            return s, tempo
        except Exception as e:
            logging.info(f"[UI Audio Playback] Decode/Tempo stream failed ({e}), falling back to direct stream: {self._audio_temp_file}")
            plain = sl_stream.FileStream(file=self._audio_temp_file)
            close_signal(getattr(self, "_audio_end_signal", None))
            self._audio_end_signal = EndSignal(plain.handle)
            self._audio_end_wait_since = None
            return plain, None

    def _recover_audio_stream_after_device_switch(self) -> bool:
        """Reopen self._audio_stream/_audio_tempo_ctrl from the still-valid
        decrypted temp file and resume playback near where it was.

        Called when a play()/pause() on the currently loaded stream raises
        outside of _play_audio() (which already handles this) — see
        _open_audio_stream_from_temp_file()'s docstring for why that
        happens. Returns whether it succeeded; a caller whose recovery
        fails should fall back to _stop_audio() so state doesn't stay
        pointed at a permanently dead stream.
        """
        if not self._audio_temp_file or not os.path.isfile(self._audio_temp_file):
            self._announce_audio_failure()
            return False
        old_ctrl = self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
        pos = None
        if old_ctrl is not None:
            try:
                pos = old_ctrl.get_position()
            except Exception:
                pos = None
        try:
            self._audio_stream, self._audio_tempo_ctrl = self._open_audio_stream_from_temp_file()
            playback_ctrl = self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
            if pos:
                try:
                    playback_ctrl.set_position(pos)
                except Exception:
                    pass
            playback_ctrl.play()
        except Exception as e:
            logging.exception(f"[UI Audio Playback] Recovery after device switch failed: {e}")
            # every caller drops the audio when this says False: say so
            self._announce_audio_failure()
            return False
        return True

    def _announce_audio_failure(self):
        """Tell the screen reader that a voice message or audio would not play: a
        failure that only reached the log left the user pressing Enter on a message
        that did nothing, with no word about why."""
        mw = self.main_window
        try:
            mw.output(mw.i18n.t("audio_playback_failed"), interrupt=True)
        except Exception:
            logging.exception("[UI Audio Playback] could not announce a playback failure")

    def _open_stream_recovering_device(self):
        """_open_audio_stream_from_temp_file(), and when it fails, one more try
        after re-initialising BASS on the current default device. A BASS_Init that
        failed once (the output device was missing while the PC woke up, a headset
        unplugged) used to leave every later stream failing with error 8 until the
        app was restarted, because nothing but a failed *play* asked for a retry."""
        try:
            return self._open_audio_stream_from_temp_file()
        except Exception as first:
            # Only a failure that is about the output device is worth re-initialising
            # BASS for: a file BASS cannot decode (41) fails again, and the reinit
            # would reload every sound and may warn about a device that is fine.
            if not _is_output_device_error(first):
                raise
            if not self.main_window.sound_system.handle_playback_failure():
                raise
            logging.info("[UI Audio Playback] stream failed (%s); BASS was re-initialised, retrying", first)
            return self._open_audio_stream_from_temp_file()

    def _play_audio(self, msg_id, duration_seconds, file_path, audio_ext=".ogg", *, voice_epoch=None, msg=None):
        """With *msg*, a file that turns out to be a link to a Save As copy that is
        gone is downloaded; without, that is a failure (it was just tried)."""
        if voice_epoch is not None and voice_epoch != getattr(self, "_voice_playback_epoch", 0):
            return
        if exit_requested(self.main_window):
            return                  # the app is closing: nothing starts
        if not os.path.isfile(file_path):
            self._announce_audio_failure()
            return

        # This can be reached two ways: synchronously from _toggle_playback
        # (file already local), or via wx.CallAfter from a background download
        # thread once a fetch finishes. The two can interleave — the user
        # taps audio A (triggers a download), then before it finishes taps
        # already-local audio B, which plays immediately; A's download then
        # completes and lands here. Without stopping whatever is currently
        # playing first, this unconditionally overwrote _audio_stream/
        # _audio_temp_file with A's — leaking B's still-running BASS channel
        # (its reference was just overwritten, so _stop_audio() could never
        # reach it again) and its decrypted temp file (never unlinked) every
        # single time this race happened.
        if self._audio_stream is not None and self._current_audio_id != msg_id:
            self._stop_audio()

        # The slow part (read, decrypt, temp file, FFmpeg for M4A) runs on a
        # worker; _on_audio_prepared() continues on the window's thread.
        job = self._begin_audio_prepare(msg_id, duration_seconds, audio_ext, voice_epoch)
        job.update(msg=msg, file_path=file_path)
        mw = self.main_window
        key, find_ffmpeg = mw.key, mw._find_api_ffmpeg

        def work():
            try:
                prepared = prepare_audio(file_path, audio_ext, key, find_ffmpeg,
                                         wanted=lambda: self._audio_job_is_current(job))
                outcome = prepared
            except Cancelled:
                return
            except SavedCopyMissing as exc:
                logging.info("[UI Audio Playback] %s", exc)
                outcome = exc
            except Exception as exc:
                logging.exception("[UI Audio Playback] Error decrypting or creating temp audio file: %s", exc)
                outcome = exc
            self._deliver_audio_job(self._on_audio_prepared, job, outcome)

        audio_executor().submit(work)

    # ── preparing off the window's thread ──────────────────────────────────

    def _begin_audio_prepare(self, msg_id, duration_seconds, audio_ext, voice_epoch):
        """Register what is being prepared; any earlier job stops being current."""
        self._audio_prepare_token = getattr(self, "_audio_prepare_token", 0) + 1
        self._audio_preparing_id = msg_id
        # The chat is the one the request was made in, not the one open when the
        # file is ready: audio keeps playing across conversation switches.
        # A buffer key's flag is down again by the time the file is ready.
        return {"token": self._audio_prepare_token, "msg_id": msg_id,
                "buffer": getattr(self.main_window, "_virtual_buffer_answering", False),
                "duration": duration_seconds, "ext": audio_ext, "voice_epoch": voice_epoch,
                "conv_jid": self.conversation.get("remoteJid", "") if self.conversation else ""}

    def _audio_job_is_current(self, job) -> bool:
        return (job["token"] == getattr(self, "_audio_prepare_token", None)
                and not getattr(self.main_window, "_shutting_down", False)
                and not exit_requested(self.main_window))

    def _deliver_audio_job(self, handler, job, outcome):
        """From the worker: continue on the window's thread, unless the panel
        is gone. A result nobody wants is cleaned up here, not leaked."""
        def deliver():
            try:
                if job.get("buffer"):
                    answer_as_buffer_key(self.main_window, handler, job, outcome)
                else:
                    handler(job, outcome)
            except Exception as exc:
                # The panel was destroyed with a job pending, or the handler
                # itself failed: log the type, free the preparing marker so the
                # message can be started again, and never delete a file that is open.
                logging.warning("[UI Audio Playback] delivering a prepared file failed: %s",
                                type(exc).__name__)
                if getattr(self, "_audio_preparing_id", None) == job.get("msg_id"):
                    self._audio_preparing_id = None
                if getattr(outcome, "path", outcome) != getattr(self, "_audio_temp_file", None):
                    discard_prepared(outcome)
        try:
            wx.CallAfter(deliver)
        except Exception:
            discard_prepared(outcome)

    def _on_audio_prepared(self, job, outcome):
        """Window thread: the file is ready (or preparing failed)."""
        if not self._audio_job_is_current(job):
            discard_prepared(outcome)
            return
        self._audio_preparing_id = None
        if isinstance(outcome, Exception):
            self._stop_audio()
            if isinstance(outcome, SavedCopyMissing) and job.get("msg"):
                if job["voice_epoch"] in (None, getattr(self, "_voice_playback_epoch", 0)):
                    self._download_then_play(job["msg_id"], job["duration"], job["msg"],
                                             job["file_path"], job["ext"], job["voice_epoch"])
                return
            self._announce_audio_failure()
            return
        if job["voice_epoch"] is not None and job["voice_epoch"] != getattr(self, "_voice_playback_epoch", 0):
            discard_prepared(outcome)
            return
        self._audio_temp_file = outcome.path
        try:
            self._audio_stream, self._audio_tempo_ctrl = self._open_stream_recovering_device()
        except Exception as e:
            # Both the decode+Tempo stream and the plain direct stream failed,
            # e.g. an OGG whose codec isn't Opus: BASS rejects it with error
            # 41. Re-encode through ffmpeg to PCM WAV (off the window's
            # thread) and retry once from that file.
            logging.info(
                "[UI Audio Playback] Direct stream also failed (%s); "
                "trying ffmpeg WAV fallback", e)
            self._audio_preparing_id = job["msg_id"]
            path, find_ffmpeg = self._audio_temp_file, self.main_window._find_api_ffmpeg

            def work():
                try:
                    result = convert_after_failed_open(
                        find_ffmpeg, path, wanted=lambda: self._audio_job_is_current(job))
                except Cancelled:
                    return
                except Exception as exc:
                    result = exc
                self._deliver_audio_job(self._on_audio_fallback_ready, job, result)

            audio_executor().submit(work)
            return
        self._start_prepared_audio(job)

    def _on_audio_fallback_ready(self, job, outcome):
        """Window thread: the FFmpeg WAV fallback finished."""
        if not self._audio_job_is_current(job):
            discard_prepared(outcome)
            return
        self._audio_preparing_id = None
        if job["voice_epoch"] is not None and job["voice_epoch"] != getattr(self, "_voice_playback_epoch", 0):
            # A recording started while FFmpeg ran. The source file is still
            # there when the conversion failed.
            discard_prepared(outcome)
            discard_prepared(self._audio_temp_file)
            self._audio_temp_file = None
            return
        if isinstance(outcome, Exception) or outcome is None:
            logging.error("[UI Audio Playback] Error creating stream: no usable conversion")
            self._stop_audio()
            self._announce_audio_failure()
            return
        self._audio_temp_file = outcome
        try:
            self._audio_stream, self._audio_tempo_ctrl = self._open_audio_stream_from_temp_file()
        except Exception as e2:
            logging.exception(
                f"[UI Audio Playback] Error creating stream from converted WAV: {e2}")
            self._stop_audio()
            self._announce_audio_failure()
            return
        self._start_prepared_audio(job)

    def _start_prepared_audio(self, job):
        msg_id, duration_seconds, voice_epoch = job["msg_id"], job["duration"], job["voice_epoch"]
        # ── Start playback ───────────────────────────────────────────────────
        # When Tempo FX is active the decode stream has no audio output of its
        # own; playback must be started on the Tempo wrapper instead.
        self._audio_stream_duration = int(duration_seconds)
        self._current_audio_id = msg_id
        self._current_audio_is_voice = voice_epoch is not None
        self._audio_conv_jid = job["conv_jid"]
        playback_ctrl = self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
        # Restore saved position (e.g. when another audio preempted this one)
        saved_pos = self._audio_positions.pop(msg_id, None)
        asked = take_start_position(self, msg_id, playback_ctrl)
        if asked is not None:
            saved_pos = asked
        if saved_pos:
            try:
                playback_ctrl.set_position(saved_pos)
            except Exception:
                pass

        try:
            playback_ctrl.play()
        except Exception as e:
            logging.exception(f"[UI Audio Playback] Error starting playback: {e}")
            # The output device may have just been switched (Settings, or a
            # fallback at startup) — BASS_Free()/BASS_Init() during that
            # switch invalidates the stream we just tried to play on (a
            # confirmed BASS behaviour, not a one-off glitch), so retrying
            # play() on the SAME playback_ctrl would fail again with the
            # same error. Reopen a fresh stream from the same (still valid)
            # decrypted temp file instead, and play that.
            if self.main_window.sound_system.handle_playback_failure():
                try:
                    self._audio_stream, self._audio_tempo_ctrl = self._open_audio_stream_from_temp_file()
                    playback_ctrl = (
                        self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
                    )
                    if saved_pos:
                        try:
                            playback_ctrl.set_position(saved_pos)
                        except Exception:
                            pass
                    playback_ctrl.play()
                except Exception as e2:
                    logging.exception(f"[UI Audio Playback] Retry after device fallback also failed: {e2}")
                    self._stop_audio()
                    self._announce_audio_failure()
                    return
            else:
                self._stop_audio()
                self._announce_audio_failure()
                return

        self._is_audio_playing = True
        self._audio_timer.Start(30)
        status_bar_changed(self)
        # Show controls only if the playing message is currently focused in the list.
        self._show_audio_controls_if_focused(msg_id)

    def _stop_audio(self):
        # A job still preparing is no longer wanted: its result is discarded.
        self._audio_prepare_token = getattr(self, "_audio_prepare_token", 0) + 1
        self._audio_preparing_id = None
        # A manual stop (or a different audio taking over) invalidates any
        # still-pending auto-chain timers — never let them start a stale audio.
        self._cancel_pending_chain_timers()
        if self._audio_timer.IsRunning():
            self._audio_timer.Stop()
        # The end sync is removed while its channel is certainly still alive:
        # before anything below can free or drop the stream.
        close_signal(getattr(self, "_audio_end_signal", None))
        self._audio_end_signal = None
        # Stop the Tempo FX controller first (it owns the audio output channel)
        if self._audio_tempo_ctrl is not None:
            try:
                self._audio_tempo_ctrl.stop()
            except Exception:
                pass
            self._audio_tempo_ctrl = None
        if self._audio_stream is not None:
            try:
                self._audio_stream.stop()
            except Exception:
                pass
            self._audio_stream = None
        self._audio_end_wait_since = None
        self._is_audio_playing = False
        self._current_audio_id = None
        self._audio_controls_anchor_id = None
        status_bar_changed(self)
        if not getattr(self, "_in_auto_chain_transition", False) and not getattr(self, "_in_auto_timer_stop", False):
            self._is_in_audio_chain = False
            # The sequence is over (user stopped it, started a different audio,
            # or left the conversation): no further focus move is coming, so
            # the rows held back during it are safe to write.
            self._release_chain_held_repaints()
        if self._audio_temp_file and os.path.exists(self._audio_temp_file):
            try:
                os.unlink(self._audio_temp_file)
            except Exception:
                pass
            self._audio_temp_file = None

    def _stop_playback_for_removed_messages(self, msg_ids: set):
        """Stop any in-app audio/video playback belonging to a message that
        is about to disappear from the list — deleted locally, deleted for
        everyone, mass-deleted, or mirrored in from a phone-side deletion
        the periodic poll picked up (MainWindow._mirror_remote_deletions()).

        Audio is allowed to keep playing in the background while the user
        scrolls/selects elsewhere (see _hide_all_media_controls()'s own
        comment), so it's matched purely by _current_audio_id — not by
        whether its row is currently focused or even still loaded in
        _sorted_messages (pagination can scroll it out of view while it
        keeps playing). Video (in-app playback via Enter, core/video_player.py
        — a live ffmpeg subprocess) is matched by _current_video_msg_id the
        same way; before this, remove_messages_by_id() never checked either
        one at all, so deleting a message that was actively playing left it
        looping/streaming with no row left in the UI to stop it from.
        """
        if self._current_audio_id in msg_ids and self._audio_stream is not None:
            self._stop_audio()
            self._hide_audio_controls()
        elif getattr(self, "_audio_preparing_id", None) in msg_ids:
            self._stop_audio()      # still being prepared: it must not start
        if self._current_video_msg_id in msg_ids:
            self._hide_all_media_controls()

    def on_message_revoked(self, msg_id: str):
        """A message was deleted for everyone by its sender, detected live
        (see MainWindow._apply_remote_revoke()). The official client swaps
        it for "Mensagem apagada" instantly, including stopping playback if
        you were mid-listen — WinZapp used to leave the original audio/
        video/text/media on screen (and audio/video still playing) until
        the next periodic remote-deletion poll, which only removes the row
        outright rather than marking it deleted, and can take a while to
        even notice.
        """
        if msg_id:
            self._stop_playback_for_removed_messages({msg_id})
        if msg_id and self._focused_msg_id() == msg_id:
            self._hide_all_media_controls()
        # Only the revoked message's own row changes text (it keeps its row —
        # a revoke protocolMessage is still displayable), so re-rendering every
        # row of the conversation for it was disproportionate.
        if not self._repaint_message_rows([msg_id]):
            self.refresh_active_conversation_messages()
        self._uncount_revoked_below_separator(msg_id)

    def _update_video_slider(self):
        try:
            pos   = self._video_player.get_position()
            total = self._video_player.get_length()
            if total > 0:
                self._set_audio_slider(int(pos / total * 1000))
        except Exception:
            pass

    def on_video_state_changed(self):
        """The video player started, paused, resumed or stopped: repaint the
        status bar now, and run the progress tick except during a pause. A video
        stopped from elsewhere needs the tick too: one more takes the controls
        away."""
        status_bar_changed(self)
        if (self._current_video_msg_id is not None and not self._video_player.is_paused
                and not self._audio_timer.IsRunning()):
            self._audio_timer.Start(30)

    def on_audio_timer(self, event):
        if self._current_video_msg_id is not None:
            if not self._video_player.is_playing:
                # Reached EOF or was stopped elsewhere (e.g. _hide_all_media_
                # controls() already cleared this — belt and suspenders for
                # any path that stops the player without going through it).
                self._current_video_msg_id = None
                self._hide_audio_controls()
                stop_idle_tick(self)
                return
            self._update_video_slider()
            if self._video_player.is_paused:
                # Nothing moves while paused: no tick until it resumes
                # (on_video_state_changed starts it again).
                stop_idle_tick(self)
            return
        if self._audio_stream is None:
            # Nothing is playing any more: a timer left ticking every 30 ms
            # does nothing but wake the UI thread.
            self._audio_timer.Stop()
            return
        try:
            _ctrl = self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
            stopped = bool(getattr(_ctrl, "is_stopped", False))
            try:
                pos   = _ctrl.get_position()
                total = _ctrl.get_length()
            except Exception:
                if stopped:
                    # The handle was freed under it (BASS was reinitialised by
                    # a device switch): nothing to tick any more. It stays
                    # loaded for Enter's recovery (_recover_audio_stream_after_
                    # device_switch), but no longer counts as playing.
                    self._audio_timer.Stop()
                    self._is_audio_playing = False
                    status_bar_changed(self)
                return
            if playback_ended(pos, total, stopped):
                # Save the ID/message before _stop_audio() clears it
                finished_id  = self._current_audio_id
                finished_msg = next(
                    (m for m in self._sorted_messages
                     if m.get("key", {}).get("id") == finished_id),
                    None,
                )
                # Which end was it? Only BASS's own end signal says it ran out
                # of data: a stop from outside (device lost, output stopped,
                # exit) is a cut-off, however close to the end it came. A
                # cut-off message is unloaded, but not "played" and not
                # followed by the next one.
                now = time.monotonic()
                since = getattr(self, "_audio_end_wait_since", None)
                if since is None:
                    since = self._audio_end_wait_since = now
                verdict = finish_verdict(pos, total, getattr(self, "_audio_end_signal", None), now - since)
                if verdict == "wait":
                    return          # the signal comes on BASS's thread; the next tick asks again
                completed = verdict == "completed"
                self._audio_end_wait_since = None
                if not completed:
                    finished_msg = None
                    if finished_id and pos:
                        # Enter goes on from here, as after a preempted message.
                        self._audio_positions[finished_id] = pos
                self._in_auto_timer_stop = True
                try:
                    self._stop_audio()
                finally:
                    self._in_auto_timer_stop = False
                if not completed:
                    # A cut-off ends any chain too: nothing follows, so the row
                    # repaints held back for it are written now.
                    self._is_in_audio_chain = False
                    self._release_chain_held_repaints()
                self._hide_audio_controls()
                # Reaching the end of playback — right where the controls
                # get hidden — is "played" for a received voice message:
                # mark it locally and tell WhatsApp so the sender sees it
                # too. See MainWindow.mark_audio_message_played()'s own
                # docstring for why this never applies to our own sends.
                will_chain = bool(finished_id) and completed and self._next_message_is_chainable_audio(finished_id)
                if will_chain:
                    # Armed HERE, before anything can queue a row repaint —
                    # not inside _auto_chain_next_audio() below. The played
                    # receipt this send-off triggers echoes back from
                    # WhatsApp onto on_message_status_update() on its own
                    # schedule, and that path knows nothing about the chain;
                    # the hold is what catches it. See
                    # _release_chain_held_repaints().
                    self._hold_status_repaints_until_chain_ends()
                if finished_msg is not None and end_marks_played(finished_msg):
                    self.main_window.mark_audio_message_played(
                        finished_msg,
                        # See mark_audio_message_played()'s own docstring:
                        # when the chain is about to move focus onto the
                        # next voice note, the row refresh is held back
                        # and fired by _auto_chain_next_audio() itself
                        # right after that focus move actually happens —
                        # not on a fixed timeout guess, which in practice
                        # could still lose the race against however long
                        # the chain's own transition actually takes.
                        skip_panel_refresh=will_chain,
                    )
                # Try to auto-play the next consecutive audio message
                if finished_id and completed:
                    self._auto_chain_next_audio(
                        finished_id,
                        pending_played_msg_id=finished_id if will_chain else None,
                    )
                return
            if total > 0:
                self._set_audio_slider(int(pos / total * 1000))
            # Any hide that landed after the sticker started (a rebuild's
            # transient focus event, a selection event) is undone here
            # while its sound plays and the user has not moved to another
            # row: the controls stay beside the player, Tab-reachable.
            if (getattr(self, "_audio_controls_anchor_id", None)
                    and self._audio_controls_anchor_id == self._current_audio_id
                    and self._focused_msg_id() in ("", self._current_audio_id)
                    and audio_in_open_chat(self)
                    and not self.audio_speed_btn.IsShown()
                    and not self.audio_slider.IsShown()
                    and any(playback_controls.shown(
                        getattr(self.main_window, "settings", None)))):
                self._show_audio_controls_if_focused()
        except Exception:
            pass

    def _set_audio_slider(self, value):
        """Move the playback slider only when its position changes.

        The timer runs every 30 ms, for detecting the end of a voice note in
        time to chain the next one. Setting the same value 33 times a second
        still raised a value-changed accessibility event and a repaint each
        time, for the screen reader to process, while a long voice note's
        slider moves one step in several ticks.
        """
        if self.audio_slider.GetValue() != value:
            self.audio_slider.SetValue(value)
            self.audio_slider.Refresh()

    def _cancel_pending_chain_timers(self):
        """Cancel any still-scheduled auto-chain wx.CallLater timers.

        The chain schedules _play_next/_start_audio (and _play_end) with
        wx.CallLater; if the user stops playback, starts a different audio, or
        navigates away before those fire, the pending timers would otherwise
        still run and start audio from an earlier point in the sequence.
        """
        for attr in ("_chain_play_timer", "_chain_start_timer", "_chain_end_timer"):
            timer = getattr(self, attr, None)
            if timer is not None:
                try:
                    timer.Stop()
                except Exception:
                    pass
                setattr(self, attr, None)
        # A "played" row refresh _auto_chain_next_audio() deferred onto the
        # (now-cancelled) chain step must still happen — otherwise the row
        # is left showing stale status until something unrelated refreshes
        # it. It just can no longer wait for the focus move that isn't
        # going to happen any more, so it fires right here instead.
        pending = getattr(self, "_pending_played_refresh_id", None)
        if pending:
            self._pending_played_refresh_id = None
            self.refresh_message_status(pending, "5")

    def _voice_sequence_enabled(self) -> bool:
        """The "play voice messages in sequence" setting (Settings > Interface).
        On by default; off, a voice note ends without starting the next one."""
        return bool(
            self.main_window.settings.get("user_interface", {}).get(
                "auto_play_voice_in_sequence", True
            )
        )

    def _next_message_is_chainable_audio(self, finished_id: str) -> bool:
        """Read-only peek at what _auto_chain_next_audio(finished_id) is
        about to do: True if it will auto-play a next voice note and move
        list focus onto it. Mirrors that method's own eligibility checks
        without any side effect — used by on_audio_timer() to decide whether
        the "played" row refresh for finished_id needs to be delayed (see
        the call site's comment)."""
        if not self._voice_sequence_enabled():
            return False
        current_jid = self.conversation.get("remoteJid", "") if self.conversation else ""
        if current_jid != self._audio_conv_jid:
            return False
        current_idx = -1
        finished_msg = None
        for i, msg in enumerate(self._sorted_messages):
            if not self._is_separator(msg) and msg.get("key", {}).get("id") == finished_id:
                current_idx = i
                finished_msg = msg
                break
        if current_idx < 0 or finished_msg is None or not self._is_voice_message(finished_msg):
            return False
        next_idx = current_idx + 1
        while next_idx < len(self._sorted_messages):
            candidate = self._sorted_messages[next_idx]
            if self._is_separator(candidate):
                next_idx += 1
                continue
            return candidate.get("messageType") == "audioMessage" and self._is_voice_message(candidate)
        return False

    def _auto_chain_next_audio(self, finished_id: str, pending_played_msg_id: str = None):
        """
        After an audio message finishes playing, automatically start the next
        consecutive audio message if one exists immediately after in the list.
        Stops at the first non-audio (or separator) message.

        pending_played_msg_id: when on_audio_timer() skipped the "played" row
        refresh for finished_id (see its own call site comment), this is
        finished_id again — this method fires that refresh itself, exactly
        once, at whichever point it's actually safe: right after the chain
        moves focus onto the next voice note if it does, or immediately if it
        turns out there's nothing to chain into after all.

        Note this ordering is NOT what keeps the screen reader quiet, and it
        never was — refresh_message_status() only queues the row and starts a
        coalescing timer, so the write lands well after this callback returns,
        and a played receipt echoing back from WhatsApp can write the same row
        without passing through here at all. _release_chain_held_repaints() is
        what actually guarantees no row is rewritten while the chain is moving
        focus; this just keeps the queued refresh from being dropped.
        """
        # Cancel any timers left over from a previous chain step before
        # scheduling new ones — a stale timer must never start audio after
        # the user has already stopped/jumped elsewhere. Also flushes
        # whatever pending "played" refresh that previous step was carrying
        # (see _cancel_pending_chain_timers()'s own comment), so it never
        # gets silently dropped by being overwritten below.
        self._cancel_pending_chain_timers()
        self._pending_played_refresh_id = pending_played_msg_id
        epoch = getattr(self, "_voice_playback_epoch", 0)

        def _flush_pending_played_refresh():
            pending = self._pending_played_refresh_id
            if pending:
                self._pending_played_refresh_id = None
                self.refresh_message_status(pending, "5")

        def _end_without_chaining():
            # The sequence stops here with no focus move left to stay clear
            # of. Releasing in these early exits too is what keeps the hold
            # from outliving a sequence the user walked away from.
            _flush_pending_played_refresh()
            self._release_chain_held_repaints()

        # Don't chain if the user has navigated to a different conversation —
        # _sorted_messages belongs to the current conversation, not the one
        # where the audio was playing.
        current_jid = self.conversation.get("remoteJid", "") if self.conversation else ""
        if current_jid != self._audio_conv_jid:
            _end_without_chaining()
            return

        # Find the index of the just-finished message
        current_idx = -1
        finished_msg = None
        for i, msg in enumerate(self._sorted_messages):
            if not self._is_separator(msg) and msg.get("key", {}).get("id") == finished_id:
                current_idx = i
                finished_msg = msg
                break
        if current_idx < 0 or finished_msg is None:
            _end_without_chaining()
            return

        # Sequential playback and transition sounds ONLY apply to voice notes (PTT),
        # not to generic attached audio/music files.
        if not self._is_voice_message(finished_msg):
            self._is_in_audio_chain = False
            _end_without_chaining()
            return

        # The user turned sequential playback off (Settings > Interface): the
        # sequence ends with the voice note that just finished.
        if not self._voice_sequence_enabled():
            self._is_in_audio_chain = False
            _end_without_chaining()
            return

        # Walk forward, skipping separators, to find the next message
        next_idx = current_idx + 1
        has_next_audio = False
        target_msg = None
        target_idx = -1
        while next_idx < len(self._sorted_messages):
            candidate = self._sorted_messages[next_idx]
            if self._is_separator(candidate):
                next_idx += 1
                continue
            if candidate.get("messageType") == "audioMessage" and self._is_voice_message(candidate):
                has_next_audio = True
                target_msg = candidate
                target_idx = next_idx
            break

        if has_next_audio and target_msg is not None:
            self._is_in_audio_chain = True
            # Normally already armed by on_audio_timer(); repeated here so a
            # direct caller of this method gets the same protection.
            self._hold_status_repaints_until_chain_ends()
            def _play_next():
                if epoch != getattr(self, "_voice_playback_epoch", 0):
                    return
                snd = getattr(self.main_window, "audio_transition_next_sound", None)
                if snd is not None:
                    try:
                        snd.play()
                    except Exception as e:
                        logging.exception(f"[UI Audio Chaining] Error playing audio_transition_next_sound: {e}")

                def _start_audio():
                    if epoch != getattr(self, "_voice_playback_epoch", 0):
                        return
                    msg_id   = target_msg.get("key", {}).get("id", "")
                    duration = (
                        (target_msg.get("message") or {}).get("audioMessage") or {}
                    ).get("seconds", 0) or 0
                    # Only move list focus to the next audio when the user is
                    # EXCLUSIVELY focused on the audio that just finished
                    # playing (current_idx). If they've moved focus one row
                    # above/below (or anywhere else) while listening, keep the
                    # chain playing but never steal their focus back. And
                    # regardless of that, respect the user's own preference
                    # (Settings > Interface) to never have the chain move
                    # focus at all — audio keeps auto-advancing either way,
                    # this only controls whether the list selection follows it.
                    auto_focus = self.main_window.settings.get("user_interface", {}).get(
                        "auto_focus_next_audio", True
                    )
                    current_focus = self.messages_list.GetFocusedItem()
                    if auto_focus and current_focus == current_idx:
                        # Told to the hold before the move, not after: the row
                        # stops being "the focused one" the instant Focus()
                        # returns, and must stay parked all the same.
                        self._chain_moving_focus_off(finished_id)
                        self.messages_list.Focus(target_idx)
                        self.messages_list.Select(target_idx, True)
                        self.messages_list.EnsureVisible(target_idx)
                    # Queue the finished row's "played" refresh. It will not
                    # be written now if the chain moved focus off it or it
                    # still has focus: the hold armed for this chain parks it
                    # (other rows are written as usual) until
                    # _release_chain_held_repaints() runs at the end. Trying to
                    # win the race by ordering the two events here is what used
                    # to be attempted, and it could not work — see that
                    # method's docstring for the measurements.
                    wx.CallAfter(_flush_pending_played_refresh)
                    clean_msg_id = bare_id(msg_id)
                    self._in_auto_chain_transition = True
                    try:
                        self._toggle_playback(
                            msg_id, duration, target_msg,
                            file_path=data_path("voice_messages", f"{clean_msg_id}.msv"),
                            audio_ext=".ogg",
                        )
                    finally:
                        self._in_auto_chain_transition = False
                self._chain_start_timer = wx.CallLater(100, _start_audio)
            self._chain_play_timer = wx.CallLater(100, _play_next)
        else:
            # No next voice note to chain into — nothing else is ever going
            # to move focus away from the finished row, so the "played"
            # refresh (if any) is safe to fire right now, and every repaint
            # held back during the sequence can finally be written.
            _flush_pending_played_refresh()
            self._release_chain_held_repaints()
            if getattr(self, "_is_in_audio_chain", False):
                def _play_end():
                    if epoch != getattr(self, "_voice_playback_epoch", 0):
                        return
                    snd = getattr(self.main_window, "audio_transition_end_sound", None)
                    if snd is not None:
                        try:
                            snd.play()
                        except Exception as e:
                            logging.exception(f"[UI Audio Chaining] Error playing audio_transition_end_sound: {e}")
                    self._is_in_audio_chain = False
                self._chain_end_timer = wx.CallLater(100, _play_end)
            else:
                self._is_in_audio_chain = False

    def _is_voice_message(self, msg: dict) -> bool:
        """Return True if msg is a voice note (PTT / mensagem de voz), not a generic audio file."""
        return is_voice_message(msg)


    def on_audio_speed_btn(self, event):
        self._audio_speed_index = (self._audio_speed_index + 1) % len(
            self._audio_speed_steps
        )
        self._apply_audio_speed()

    def _on_audio_speed_decrease(self, event):
        """Alt+, — step down one speed level (wraps at minimum)."""
        if self._audio_speed_index > 0:
            self._audio_speed_index -= 1
            self._apply_audio_speed()

    def _on_audio_speed_increase(self, event):
        """Alt+. — step up one speed level (wraps at maximum)."""
        if self._audio_speed_index < len(self._audio_speed_steps) - 1:
            self._audio_speed_index += 1
            self._apply_audio_speed()

    def _apply_audio_speed(self):
        """Apply the current speed index to the active stream and persist it."""
        speed = self._audio_speed_steps[self._audio_speed_index]
        self.audio_speed_btn.SetLabel(self._format_speed(speed))
        if self._current_video_msg_id is not None and self._video_player.is_playing:
            self._video_player.set_speed(speed)
        elif self._audio_tempo_ctrl is not None:
            try:
                self._audio_tempo_ctrl.tempo = self._audio_tempo_map[speed]
            except Exception:
                pass
        self.main_window.settings.setdefault("audio_playback", {})["audio_default_speed"] = speed
        self.main_window._schedule_save_settings(delay=0.5)

    def audio_progress_seconds(self):
        """(position, length) in whole seconds of the voice message or video
        now playing, or None when nothing is."""
        if self._current_video_msg_id is not None and self._video_player.is_playing:
            total = self._video_player.get_length_seconds()
            if total > 0:
                return int(self._video_player.get_position_seconds()), int(total)
            return None
        if self._audio_stream is None or self._audio_stream_duration <= 0:
            return None
        _ctrl = self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
        if getattr(_ctrl, "is_stopped", False):
            return None     # over, whatever its position says: the timer is about to unload it
        length = _ctrl.get_length()
        duration = int(self._audio_stream_duration)
        if length <= 0:
            return 0, duration
        return int(_ctrl.get_position() / length * duration), duration

    def audio_playback_status(self):
        """"playing", "paused" or None, for the status bar (core/playback_state.py)."""
        if self._current_video_msg_id is not None and self._video_player.is_playing:
            return "paused" if self._video_player.is_paused else "playing"
        ctrl = self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
        return playback_status(
            ctrl is not None, bool(self._is_audio_playing),
            bool(getattr(ctrl, "is_stopped", False)))

    def audio_progress_spoken(self) -> str:
        """The slider's accessible value: "1 minute and 40 seconds of 2 minutes
        and 29 seconds" in the app's language, "" when nothing is playing."""
        progress = self.audio_progress_seconds()
        if progress is None:
            return ""
        i18n = self.main_window.i18n
        return spoken_progress(progress[0], progress[1], i18n.t, i18n.language)

    def _notify_audio_progress_changed(self):
        """Tell the screen reader the slider's value changed (after a seek)."""
        try:
            wx.Accessible.NotifyEvent(
                wx.ACC_EVENT_OBJECT_VALUECHANGE, self.audio_slider,
                wx.OBJID_CLIENT, wx.ACC_SELF,
            )
        except Exception:
            pass

    def on_audio_slider(self, event):
        if self._current_video_msg_id is not None and self._video_player.is_playing:
            try:
                val   = self.audio_slider.GetValue()
                total = self._video_player.get_length()
                if total > 0:
                    self._video_player.set_position(int(val / 1000 * total))
                    self._notify_audio_progress_changed()
            except Exception:
                pass
            return
        if self._audio_stream is None:
            return
        try:
            # Seek on the same control that's actually playing and that
            # on_audio_timer() reads position back from — when Tempo FX is
            # active, _audio_stream is a decode-only source with no direct
            # audio output; playback runs through _audio_tempo_ctrl instead.
            # Setting position on the raw decode stream still "worked" in
            # that it eventually reached the new position, but only once
            # Tempo's own already-decoded-ahead buffer finished draining
            # first — reported live as audio taking a long time to resume
            # after a slider seek.
            _ctrl = self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
            val   = self.audio_slider.GetValue()
            total = _ctrl.get_length()
            _ctrl.set_position(int(val / 1000 * total))
            self._notify_audio_progress_changed()
        except Exception:
            pass

    def seek_active_playback_by(self, delta_seconds: float) -> bool:
        """Seek the currently playing voice message or video by *delta_seconds*
        (negative = backward), clamped to [0, length - 1]. Returns False when
        nothing is playing, so callers (keyboard shortcuts) can fall through
        to their normal behavior instead. Issue #17.

        The upper clamp is `length - 1`, not `length`: landing exactly on the
        reported length is what BASS_ChannelSetPosition can reject with a
        BassError for a decoded stream (issue #305, see
        seek_active_playback_to_edge()'s own docstring) — seeking far enough
        forward (Shift+Right/PageDown near the end of a track) used to hit
        that same boundary and silently do nothing instead of clamping to the
        end."""
        if self._current_video_msg_id is not None and self._video_player.is_playing:
            try:
                total = self._video_player.get_length()
                if total <= 0:
                    return False
                pos = self._video_player.get_position()
                delta_bytes = self._video_player.seconds_to_bytes(abs(delta_seconds))
                if delta_seconds < 0:
                    delta_bytes = -delta_bytes
                new_pos = max(0, min(total - 1, pos + delta_bytes))
                self._video_player.set_position(new_pos)
                self._update_video_slider()
                self._notify_audio_progress_changed()
                return True
            except Exception:
                return False
        if self._audio_stream is None:
            return False
        try:
            _ctrl = self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
            total = _ctrl.get_length()
            if total <= 0:
                return False
            pos = _ctrl.get_position()
            delta_bytes = _ctrl.seconds_to_bytes(abs(delta_seconds))
            if delta_seconds < 0:
                delta_bytes = -delta_bytes
            new_pos = max(0, min(total - 1, pos + delta_bytes))
            _ctrl.set_position(new_pos)
            self._notify_audio_progress_changed()
            return True
        except Exception:
            return False

    def seek_active_playback_to_edge(self, to_end: bool) -> bool:
        """Seek the currently playing voice message or video to its very
        start (to_end=False) or end (to_end=True). Issue #17.

        Landing exactly on the reported length is what BASS_ChannelSetPosition
        can reject with a BassError for a decoded stream (issue #305: Shift+End
        raised, was swallowed by the except below, and the keypress fell
        through to "select to end of list" instead of seeking) — Shift+Home's
        `0` never hits that edge case, which is why only one direction failed.
        `total - 1` is one BASS byte short of the true end, imperceptible to a
        listener, and never hands BASS the rejected boundary value.

        The video branch goes through the same kind of BASS channel
        underneath (video_player._audio_ctrl()), but video_player.set_position()
        already swallows that exception itself and returns silently — so it
        never actually hit issue #305's symptom (the failure never reached
        this method's own except, and this method kept returning True). Its
        bug was a different, quieter one: the seek to the exact end silently
        did nothing while still reporting success. The same clamp fixes that
        too, so it gets it for consistency, not because it shared the
        reported bug."""
        if self._current_video_msg_id is not None and self._video_player.is_playing:
            try:
                total = self._video_player.get_length()
                if total <= 0:
                    return False
                self._video_player.set_position(max(0, total - 1) if to_end else 0)
                self._update_video_slider()
                self._notify_audio_progress_changed()
                return True
            except Exception:
                return False
        if self._audio_stream is None:
            return False
        try:
            _ctrl = self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
            total = _ctrl.get_length()
            if total <= 0:
                return False
            _ctrl.set_position(max(0, total - 1) if to_end else 0)
            self._notify_audio_progress_changed()
            return True
        except Exception:
            return False

    def _order_audio_controls_in_tab(self):
        """Speed (then the bar) before Describe for a sticker's sound only.

        The describe button ("Ler o texto nesse computador" for a sticker)
        lives in _media_action_slot, created before the audio controls, so
        Tab reached it before the speed button -- reported live: beside a
        sticker's player, speed comes first. The slot and the audio
        controls are siblings on conversation_panel, so the speed button
        moves before the slot (and with it before every button inside)
        while the activated sticker's anchor holds; voice and video keep
        the creation order, restored here on their next show."""
        slot = getattr(self, "_media_action_slot", None)
        move_before = getattr(self.audio_speed_btn, "MoveBeforeInTabOrder", None)
        move_after = getattr(self.audio_speed_btn, "MoveAfterInTabOrder", None)
        if slot is None or move_before is None or move_after is None:
            return
        anchor = getattr(self, "_audio_controls_anchor_id", None)
        sticker = bool(anchor) and anchor == getattr(self, "_current_audio_id", None) \
            and getattr(self, "_current_video_msg_id", None) is None
        if sticker:
            move_before(slot)
        else:
            # Creation order: after the contact buttons, where
            # conversations.py builds the audio controls.
            move_after(getattr(self, "_contact_save_btn", None) or slot)
        slider_after = getattr(self.audio_slider, "MoveAfterInTabOrder", None)
        if slider_after is not None:
            slider_after(self.audio_speed_btn)

    def _show_audio_controls(self):
        # Each may be left out in Settings (core/playback_controls.py); the
        # shortcuts act on the stream either way.
        self._order_audio_controls_in_tab()
        speed, progress = playback_controls.shown(getattr(self.main_window, "settings", None))
        self.audio_speed_btn.Show(speed)
        self.audio_progress_label.Show(progress)
        self.audio_slider.Show(progress)
        self.conversation_panel.Layout()
        if progress:
            self._notify_audio_progress_changed()

    def _show_audio_controls_if_focused(self, msg_id=None):
        """Re-assert the speed/progress controls when the loaded audio's row
        is the focused one.

        Visibility used to be decided only when playback first started
        (_play_audio) and when list focus moved (_on_message_focused).
        Pausing and resuming the same row -- Enter on a sticker with sound,
        whose whole sound lasts seconds, is the reported case -- returned
        from the toggle without touching the controls, so any hide in
        between (navigating away and back by Tab, a selection/rebuild
        event) left the resumed sound playing with no speed button beside
        it, unlike a voice note. Every play/pause/resume transition calls
        this; a row that is not focused still gets no controls. A sticker
        the user activated is the exception: its anchor (see
        _toggle_playback) stands in for the focused row, because a channel
        rebuild between Enter and playback can leave _focused_msg_id()
        pointing elsewhere through no move of the user's."""
        if msg_id is None:
            msg_id = getattr(self, "_current_audio_id", None)
        if not audio_in_open_chat(self):
            # Audio keeps playing across a chat switch; its controls stay
            # with its own chat (navigate_to_conversation re-shows them).
            return
        if msg_id and (self._focused_msg_id() == msg_id
                       or getattr(self, "_audio_controls_anchor_id", None) == msg_id):
            self._show_audio_controls()
            self.audio_speed_btn.SetLabel(
                self._format_speed(self._audio_speed_steps[self._audio_speed_index]))

    def _update_audio_controls_for_row(self, idx: int, *, rebuild_done=False):
        """Re-decide the speed/progress controls for the row now focused,
        after a rebuild that may have fired no (or a transient) focus
        event of its own -- populate_messages() calls this through
        _update_focused_row_controls(), beside Retornar ligação, Ler mais
        and Reações, which were already re-decided there while the audio
        controls were not: a channel refresh while a sticker's sound
        played hid them and nothing brought them back."""
        if getattr(self, "_populating_messages", False) and not rebuild_done:
            # A transient focus event mid-rebuild, on a row the user never
            # moved to: populate_messages() re-decides with rebuild_done
            # once the focused row is final.
            return
        sorted_messages = getattr(self, "_sorted_messages", [])
        if not 0 <= idx < len(sorted_messages):
            return              # no row focused: nothing tells where the user is
        m = sorted_messages[idx]
        row_id = "" if self._is_separator(m) else m.get("key", {}).get("id", "")
        if not rebuild_done and row_id != getattr(self, "_audio_controls_anchor_id", None):
            # The user moved to another row, or to the separator: the
            # activated sticker no longer owns the controls -- also while its
            # sound is still downloading, or it would show them beside this
            # row when the download lands. A rebuild moving focus on its own
            # (a channel refresh) is exactly what the anchor outlives.
            self._audio_controls_anchor_id = None
        if getattr(self, "_current_audio_id", None) is None \
                or getattr(self, "_audio_stream", None) is None:
            return
        if row_id and row_id == self._current_audio_id:
            self._show_audio_controls_if_focused()
        else:
            self._hide_audio_controls()

    def _hide_audio_controls(self):
        focused = wx.Window.FindFocus()
        audio_ctrls = (
            getattr(self, "audio_speed_btn", None),
            getattr(self, "audio_slider", None),
            getattr(self, "audio_progress_label", None),
        )
        if focused is not None and any(focused == c for c in audio_ctrls if c is not None):
            if hasattr(self, "messages_list") and self.messages_list.IsShown():
                self.messages_list.SetFocus()
        self.audio_speed_btn.Hide()
        self.audio_progress_label.Hide()
        self.audio_slider.Hide()
        if self.conversation_panel.IsShown():
            self.conversation_panel.Layout()

    def _format_speed(self, speed):
        return speed_text(speed, self.main_window.i18n)
