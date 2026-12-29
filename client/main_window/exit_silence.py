"""Silence the app at the moment an exit is confirmed.

The teardown that follows a confirmed exit (closing the WhatsApp session,
flushing writes, stopping helper processes) takes seconds, and a voice message
that was playing kept playing through all of it because nothing in that path
stopped the audio. The window is hidden at once; the sound has to stop at once
too.

`silence_for_exit()` is the single place that does it. Every way out calls it:
the Exit menu item and the tray (quit_all_accounts), closing the only running
account, real_exit(), a Windows session end and an IPC quit (through
_perform_shutdown). It is idempotent, so the paths that run one after another
cost nothing.
"""

import logging
import threading
import time

import wx

_lock = threading.Lock()


def exit_requested(window) -> bool:
    """True from the moment an exit was confirmed. Nothing new may start playing,
    and a launch of this account is told to wait for this process to end (the
    listener's closing_predicate, docs/reference/start-after-closing-instance.md).
    silence_for_exit() is the only place that sets it: setting it elsewhere first
    would make that call think the sound is already off."""
    return bool(getattr(window, "_exit_requested", False))


def closing(window) -> bool:
    """An exit was confirmed, or Windows is ending the session: nobody is there to
    answer a question any more."""
    return exit_requested(window) or bool(getattr(window, "_shutting_down", False))


def calls_closed(window) -> bool:
    """True once an exit was confirmed (every teardown path confirms it first):
    no call may be answered, rung, opened in a dialog, or given an audio device
    any more. Not _shutting_down alone: a Windows shutdown another program
    vetoed sets that for a while, and calls must ring again then."""
    return exit_requested(window)


def _close_call_surface(window) -> None:
    """Take the incoming-call dialogs away (they could still be answered) and
    drop the ringing state. Local only: nothing is said to WhatsApp. UI thread."""
    stop = getattr(window, "stop_all_incoming_call_alerts", None)
    if callable(stop):
        try:
            stop(keep_audio_monitor=True)
        except Exception:
            logging.debug("[shutdown] closing the call dialogs failed", exc_info=True)
    close_monitor = getattr(window, "_stop_incoming_call_audio_monitor", None)
    if callable(close_monitor):
        # Closing the audio stream can wait on the audio driver: not on the UI
        # thread. One thread for the exit, and the teardown closes it too if
        # this one has not got there (the close is idempotent).
        threading.Thread(target=exit_step, args=("ring monitor", close_monitor),
                         daemon=True, name="exit-ring-monitor").start()


def _stop_call(window) -> None:
    """The other person's voice and the user's microphone (and camera) end with
    the confirmation, not with this account's own teardown: with other accounts
    open that one starts only after they have closed, up to PEERS_BUDGET_SECONDS
    later. Off the calling thread, because closing the audio devices can wait on
    their driver. The teardown makes the same call; whoever comes first takes the
    session (CallsMixin._take_call_audio_session). Nothing starts without a call."""
    stop = getattr(window, "_stop_voice_call_audio", None)
    if callable(stop) and (getattr(window, "_active_voice_call", None)
                           or getattr(window, "_call_audio_session", None) is not None):
        threading.Thread(target=exit_step, args=("call audio", stop),
                         daemon=True, name="exit-call-audio").start()


def _stop_ui_playback(window) -> None:
    """The conversation panel's own state: the voice message and the video in
    it, their timers, the auto-chain to the next voice message and the
    decrypted temporary copy. UI thread only."""
    _close_call_surface(window)
    panel = getattr(window, "conversations_panel", None)
    for name in ("_stop_audio", "_hide_all_media_controls"):
        stop = getattr(panel, name, None)
        if callable(stop):
            try:
                stop()
            except Exception:
                logging.debug("[shutdown] %s failed", name, exc_info=True)


def silence_for_exit(window) -> bool:
    """Stop every sound now and refuse new ones. Never raises; waits for nothing.

    The audio engine is stopped first, from whatever thread this is, so the
    sound ends within the time of one BASS call; the panel's own bookkeeping
    follows on the UI thread and a call's devices on a thread of their own.
    Returns True when this call did the work, False
    when an earlier one already had."""
    with _lock:
        if exit_requested(window):
            return False
        window._exit_requested = True
    started = time.perf_counter()
    window._exit_confirmed_at = started
    try:
        silence = getattr(getattr(window, "sound_system", None), "silence_for_exit", None)
        if callable(silence):
            silence()
    except Exception:
        logging.debug("[shutdown] stopping the audio engine failed", exc_info=True)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    exit_step("call audio", _stop_call, window)
    try:
        # The sound is already off; the panel's own bookkeeping (and the video
        # player's ffmpeg, which can take up to 2 s to be reaped) goes after
        # whatever the caller does next, such as hiding the window.
        wx.CallAfter(_stop_ui_playback, window)
    except Exception:
        logging.debug("[shutdown] handing the playback stop to the UI failed", exc_info=True)
    audit = getattr(window, "_shutdown_audit", None)
    if callable(audit):
        audit("[shutdown] sound stopped %.0f ms after the exit was confirmed" % elapsed_ms)
    return True


def arm_exit_before_real_exit(window) -> None:
    """For an exit that does something else before real_exit() (asking the other
    accounts, handing over to one): the window is already hidden and silent and
    cannot come back, so if real_exit() is never reached the process still ends.
    Its own deadline, armed there, is the earlier one in every normal exit."""
    from core.quit_peers import PEERS_BUDGET_SECONDS
    from main_window import window_lifecycle
    window_lifecycle._arm_hard_exit(
        PEERS_BUDGET_SECONDS + window_lifecycle.WindowLifecycleMixin._QUIT_HARD_DEADLINE_SECONDS,
        "the exit was confirmed but did not finish",
        audit=getattr(window, "_shutdown_audit", None))


def exit_step(name: str, step, *args):
    """Run one teardown step so that its failure cannot stop the next one.
    Logs the type of the failure (never its text: it may name a person) and
    returns the step's result, or None."""
    try:
        return step(*args)
    except Exception as exc:
        logging.warning("[shutdown] step %s failed: %s", name, type(exc).__name__, exc_info=True)
        return None


def exit_phase(window, name: str) -> None:
    """One line in shutdown_audit.log: *name* reached, in milliseconds since the
    exit was confirmed. The phases of a real teardown can then be read from a
    real run (nothing here waits, and nothing is logged before an exit)."""
    began = getattr(window, "_exit_confirmed_at", None)
    audit = getattr(window, "_shutdown_audit", None)
    if began is None or not callable(audit):
        return
    try:
        audit("[shutdown] phase %s +%.0f ms" % (name, (time.perf_counter() - began) * 1000.0))
    except Exception:
        pass
