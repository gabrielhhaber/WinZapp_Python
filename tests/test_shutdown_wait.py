"""Tests for the "Sair" (Exit) shutdown wait.

Reported live: after the WPPConnect graceful-shutdown fix (waiting for Chrome
to close cleanly instead of taskkill /F /T'ing it immediately, to avoid
corrupting the linked-device credentials in its LevelDB profile — see
_stop_wpp_server()'s own docstring), clicking "Sair" made WinZapp's window sit
there tagged "Not Responding" by Windows for tens of seconds before actually
closing.

Two compounding bugs, both here:

1. real_exit() called _stop_wpp_server() directly on the wx main thread. That
   method can legitimately block for the whole graceful-stop budget (an HTTP
   request plus a poll loop) — which stops the message loop from pumping for
   that whole time, and Windows marks any window whose message loop goes quiet
   for a few seconds as "Not Responding". real_exit() must never call it
   synchronously.

2. The HTTP request and the poll loop after it each had their OWN full budget
   (25s + 25s = 50s worst case) instead of sharing one. Even off the main
   thread, a 50s wait to quit is bad on its own merits.
"""

import inspect
import threading
from types import SimpleNamespace

import pytest

from main import MainWindow
from main_window import window_lifecycle


class TestRealExitDoesNotBlockTheMainThread:
    def test_the_window_hides_at_once_and_the_teardown_waits_for_its_own_thread(self, monkeypatch):
        """Asked on the thread of the window: what blocks (_perform_shutdown, with
        the graceful stop in it) used to run right there and freeze the message
        loop, "Not Responding" for tens of seconds."""
        did, handed = [], []
        monkeypatch.setattr(window_lifecycle, "_arm_hard_exit", lambda *a, **k: None)
        monkeypatch.setattr(window_lifecycle, "silence_for_exit", lambda window: None)
        monkeypatch.setattr(window_lifecycle, "_start_exit_thread",
                            lambda work, name: handed.append(work))
        window = SimpleNamespace(
            _QUIT_HARD_DEADLINE_SECONDS=150.0, Hide=lambda: did.append("hide"),
            _perform_shutdown=lambda: did.append("teardown") or True,
            _purge_account_if_requested=lambda: None,
            _terminate_process=lambda: did.append("terminate"))
        MainWindow.real_exit(window)
        assert did == ["hide"] and len(handed) == 1
        handed[0]()
        assert did == ["hide", "teardown", "terminate"]

    def test_that_thread_is_not_the_one_that_asked(self):
        ran, done = [], threading.Event()

        def work():
            ran.append(threading.current_thread())
            done.set()
        window_lifecycle._start_exit_thread(work, "winzapp-shutdown")
        assert done.wait(5)
        assert ran[0] is not threading.current_thread() and ran[0].daemon


class TestGracefulStopBudgetIsBounded:
    def test_no_poll_loop_waits_for_an_impossible_condition(self):
        """The real, dominant bug behind the reported corruption: WPPConnect
        Server is a persistent multi-session host that never exits or
        releases its port just because one session's /close-session call
        succeeded — other sessions may still be using it. A poll loop
        waiting for proc.poll()/port-release as "did it close gracefully"
        can therefore never come true, guaranteeing every single exit burned
        the whole grace budget and fell through to taskkill /F /T
        regardless of whether Chrome itself had already closed cleanly in
        under a second. That poll loop must not come back."""
        src = inspect.getsource(MainWindow._stop_wpp_server)
        # proc.poll()/the port lookup are still legitimately used once, to
        # decide *which PID to terminate* — what must be gone is a loop that
        # waits/sleeps on either of them as a "did it close gracefully" signal.
        assert "while time.time()" not in src
        assert "time.sleep(" not in src
        assert "_find_pid_listening_on_port" in src, (
            "the port-lookup helper is still legitimately needed to locate "
            "the process to terminate — just not as a 'did it close "
            "gracefully' signal to poll on"
        )

    def test_the_http_response_is_read_but_not_trusted_as_proof(self):
        """This assertion used to say the opposite, and was wrong.

        The old claim was that close-session `await`s client.close(), so a 200
        proves Chrome is down and nothing further need be polled. wppconnect's
        close() (node_modules, api/whatsapp.js) does not support that: it
        returns true without closing anything when the page is already closed,
        and wraps both page.close() and browser.close() in `.catch(() => null)`,
        so a failure or a hang also reports success. Sessions kept coming back
        unpaired because of it — see test_shutdown_closing_state.py.

        The response is still read (a non-200 is worth logging), but the
        decision to kill now rests on the two waits that follow it."""
        src = inspect.getsource(MainWindow._stop_wpp_server)
        assert "resp.status_code == 200" in src
        assert "_wait_for_session_flushed" in src
        assert "wait_for_profile_release" in src
        # The request's own timeout stays derived from the graceful-stop budget,
        # now routed through the clipper so a Windows shutdown can shrink it.
        assert "_phase_timeout(self._WPP_GRACEFUL_STOP_SECONDS)" in src

    def test_the_budget_is_short_enough_to_feel_like_quitting(self):
        """Not a hard number the user asked for, just a sanity ceiling: the old
        50s-worst-case regression must not come back, and the original 2s flat
        sleep (the thing that started this whole chain of fixes, by corrupting
        the WhatsApp Web session) must not either."""
        assert 2 < MainWindow._WPP_GRACEFUL_STOP_SECONDS <= 15


class TestPerformShutdownReentrancyIsAtomic:
    """The gap found by re-reviewing _perform_shutdown() against
    _on_end_session(): the original `if getattr(self, "_shutting_down",
    False): return` / `self._shutting_down = True` pair was a plain
    check-then-set with no lock. A local quit (real_exit()'s background
    teardown thread) racing a WM_ENDSESSION or an IPC "quit" from another
    account (both delivered on the wx main thread) could both observe
    _shutting_down as still False and both proceed into a full
    _stop_wpp_server() concurrently. _teardown_started_lock closes that."""

    def test_the_check_and_set_are_inside_the_lock(self):
        src = inspect.getsource(MainWindow._perform_shutdown)
        lock_pos = src.index("with self._teardown_started_lock:")
        guard_pos = src.index('getattr(self, "_shutting_down", False)')
        set_pos = src.index("self._shutting_down = True")
        assert lock_pos < guard_pos < set_pos, (
            "the check-then-set must both happen inside the lock, not just "
            "one of them"
        )

    def test_the_windows_teardown_uses_the_same_lock(self):
        """Both Windows handlers delegate here, so this is the one place the
        WM_QUERYENDSESSION / WM_ENDSESSION side takes the flag."""
        src = inspect.getsource(MainWindow._run_windows_session_teardown)
        assert "self._teardown_started_lock" in src, (
            "the Windows teardown must guard its own _shutting_down "
            "check-and-set with the same lock _perform_shutdown() uses, or "
            "the two can still race each other"
        )
