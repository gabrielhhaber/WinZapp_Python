"""Tests for MainWindow._on_end_session()'s self-healing _shutting_down reset.

_shutting_down is never reset anywhere else in the codebase, and every
logout-detection guard added against the self-inflicted-close bug
(on_connection_update's "close" branch, on_wpp_status_find,
check_wa_connection_http's CLOSED auto-start) now trusts it permanently for
the rest of the process's life once set. The teardown sets it on
WM_QUERYENDSESSION, and another app can still veto the shutdown after that,
of which wx says nothing. If the process keeps running, _shutting_down would
otherwise stay True forever, silently disabling real logout detection for the
rest of the session.

WM_ENDSESSION is different: wx delivers it only when the session does end. A
process that is still there some seconds later quits by itself.

WebSocketClient/MainWindow are not directly involved here; only
the handlers and the timers they arm are exercised, bound onto a stub (no
wx.App / real Windows session needed).
"""

import threading
import time
from types import SimpleNamespace

import pytest

from main import MainWindow
from main_window import session_lifecycle, window_lifecycle


class _Stub:
    _on_end_session = MainWindow._on_end_session
    # The body moved here when the teardown was hoisted to WM_QUERYENDSESSION
    # (Windows kills our Node before WM_ENDSESSION); _on_end_session now only
    # delegates. Everything this file pins is behaviour of the shared method,
    # reached through the handler exactly as production reaches it.
    _run_windows_session_teardown = MainWindow._run_windows_session_teardown
    _END_SESSION_UNSTICK_SECONDS = 0.05
    # Not the shipped 4 s: a caller that finds the teardown owned elsewhere
    # waits this long for real, and nothing here asserts on the figure.
    _WINDOWS_SHUTDOWN_BUDGET = 0.05

    def __init__(self, already_shutting_down=False):
        self._shutting_down = already_shutting_down
        self._teardown_started_lock = threading.Lock()
        self._teardown_complete_event = threading.Event()
        self.stop_wpp_server_calls = 0
        self.flush_calls = 0
        self.restart_calls = 0

    def _restart_wpp_after_cancelled_shutdown(self):
        self.restart_calls += 1

    def _shutdown_audit(self, msg):
        pass

    def _stop_wpp_server(self, budget=None):
        self.stop_wpp_server_calls += 1

    def _flush_pending_debounced_saves(self, round_wait=None):
        self.flush_calls += 1

    def GetHandle(self):
        return 0


class _FakeEvent:
    def __init__(self):
        self.skipped = False

    def Skip(self):
        self.skipped = True


class TestShuttingDownIsSetImmediately:
    def test_flag_set_and_stop_wpp_server_called(self):
        s = _Stub()
        event = _FakeEvent()

        s._on_end_session(event)

        assert s._shutting_down is True
        assert s.stop_wpp_server_calls == 1
        # Deliberately NOT skipped: Skip() resumes the handler search and
        # reaches wxApp::OnEndSession (DeleteAllTLWs/OnExit/exit()), spending a
        # Windows budget this teardown has already used. See
        # tests/test_windows_shutdown_handlers.py.
        assert event.skipped is False

    def test_signals_teardown_complete_when_it_owns_teardown(self):
        """A real_exit()/_ipc_quit() call that lost the lock race waits on
        this event before self-terminating -- if this path never sets it,
        that caller sits out its full 60-85s bound instead of noticing this
        one already finished in a few milliseconds."""
        s = _Stub()

        s._on_end_session(_FakeEvent())

        assert s._teardown_complete_event.is_set()


class TestDoesNotDoubleTeardownWhenAlreadyInProgress:
    """The gap found by re-reviewing this method against _perform_shutdown():
    both used to set/check _shutting_down without any shared lock, so a
    local quit (real_exit()'s background thread) racing a WM_ENDSESSION (or
    an IPC "quit" from another account, also delivered on the wx main
    thread) could see _shutting_down still False on both sides and BOTH
    call _stop_wpp_server() concurrently -- two threads racing on the same
    self.wpp_process and taskkill target. _teardown_started_lock closes
    that: whichever caller wins the lock proceeds normally, the other
    (finding _shutting_down already True inside the lock) must not repeat
    the teardown or arm a second unstick timer."""

    def test_stop_wpp_server_is_not_called_again_when_teardown_already_started(self):
        s = _Stub(already_shutting_down=True)
        event = _FakeEvent()

        s._on_end_session(event)

        assert s.stop_wpp_server_calls == 0
        assert s.flush_calls == 0
        # Deliberately NOT skipped: Skip() resumes the handler search and
        # reaches wxApp::OnEndSession (DeleteAllTLWs/OnExit/exit()), spending a
        # Windows budget this teardown has already used. See
        # tests/test_windows_shutdown_handlers.py.
        assert event.skipped is False

    def test_does_not_signal_completion_for_teardown_it_does_not_own(self):
        """This path only skips out of the way -- the OTHER path (still
        genuinely running) is the one whose own finish should set the event,
        not this early return."""
        s = _Stub(already_shutting_down=True)

        s._on_end_session(_FakeEvent())

        assert not s._teardown_complete_event.is_set()

    def test_shutting_down_stays_true_and_no_unstick_timer_is_armed(self):
        """Arming a second unstick timer here would, after
        _END_SESSION_UNSTICK_SECONDS, reset _shutting_down back to False
        while the OTHER path's teardown might still genuinely be running --
        reopening the exact self-inflicted-logout window this flag exists
        to close."""
        s = _Stub(already_shutting_down=True)
        s._END_SESSION_UNSTICK_SECONDS = 0.05

        s._on_end_session(_FakeEvent())
        assert s._shutting_down is True

        time.sleep(0.3)  # well past the (would-be) unstick window

        assert s._shutting_down is True, (
            "no second unstick timer should have been armed by this call"
        )


class TestTheSessionReallyEnds:
    """wxWidgets 3.4 destroys no native window after WM_ENDSESSION, so a process
    that lives on would leave every closed dialog on screen."""

    #: Closing the database is what waits for the drafts to be written.
    SAVED_THEN_QUIT = ["audit", "deadline", "settings file", "settings", "drafts",
                       "database", ("quit", True)]

    @pytest.fixture
    def timers(self, monkeypatch):
        armed = []

        class _Timer:
            def __init__(self, seconds, run):
                self.seconds, self.run, self.started = seconds, run, False
                armed.append(self)

            def start(self):
                self.started = True

        monkeypatch.setattr(session_lifecycle.threading, "Timer", _Timer)
        monkeypatch.setattr(window_lifecycle, "_arm_hard_exit",
                            lambda seconds, reason, audit=None: self.window.order.append("deadline"))
        return armed

    def _window(self, **kwargs):
        s = self.window = _Stub(**kwargs)
        s._EXIT_HARD_DEADLINE_SECONDS = 8.0
        s._SESSION_END_EXIT_SECONDS = 8.0
        s._TEARDOWN_OWNED_ELSEWHERE_WAIT_SECONDS = 5
        s._leave_after_session_end = MainWindow._leave_after_session_end.__get__(s)
        s.order = []
        s._shutdown_audit = lambda msg: s.order.append("audit")
        s._terminate_process = lambda: s.order.append(
            ("quit", s._teardown_complete_event.is_set()))
        s._write_pending_settings_file = lambda: s.order.append("settings file")
        s._flush_pending_debounced_saves = lambda wait: s.order.append("settings")
        s.db = SimpleNamespace(close=lambda: s.order.append("database"))
        s.conversations_panel = SimpleNamespace(
            flush_message_drafts=lambda: s.order.append("drafts"))
        return s

    def test_a_process_windows_left_running_quits(self, timers):
        s = self._window()
        s._on_end_session(_FakeEvent())
        leave = timers[-1]
        assert (leave.seconds, leave.started, leave.daemon) == (8.0, True, True)
        s.order.clear()
        leave.run()
        assert s.order == self.SAVED_THEN_QUIT

    def test_a_save_that_fails_does_not_keep_the_process(self, timers):
        def fail():
            raise OSError("disk full")
        s = self._window()
        s._on_end_session(_FakeEvent())
        s.order.clear()
        s._write_pending_settings_file = s._flush_pending_debounced_saves = s.db.close = fail
        s.conversations_panel.flush_message_drafts = fail
        timers[-1].run()
        assert s.order == ["audit", "deadline", ("quit", True)]

    def test_without_that_timer_the_other_recovery_still_works(self, timers):
        def fail():
            raise RuntimeError("no thread")
        s = self._window()
        s._leave_after_session_end = fail
        s._on_end_session(_FakeEvent())
        timers[0].run()
        assert s.restart_calls == 1 and s._shutting_down is False

    def test_it_does_not_cut_a_quit_that_is_still_stopping_the_engine(self, timers):
        s = self._window(already_shutting_down=True)
        s._on_end_session(_FakeEvent())
        assert len(timers) == 1
        s.order.clear()
        leaving = threading.Thread(target=timers[0].run, daemon=True)
        leaving.start()
        leaving.join(0.2)
        assert s.order == ["audit"]
        s._teardown_complete_event.set()
        leaving.join(5)
        assert s.order == self.SAVED_THEN_QUIT

    def test_it_is_not_taken_for_a_cancelled_shutdown(self, timers):
        """Restarting the engine just before the process quits would kill it in
        the middle of a session."""
        s = self._window()
        s._run_windows_session_teardown("WM_QUERYENDSESSION")
        unstick = timers[0]
        s._on_end_session(_FakeEvent())
        unstick.run()
        assert s.restart_calls == 0 and s._shutting_down is True
        assert s._teardown_complete_event.is_set()

    def test_a_cancelled_shutdown_tries_the_owed_saves_again(self, timers, monkeypatch):
        """The flush armed no retry, since it was leaving. It comes before the
        engine restart, and a failure there does not prevent that restart."""
        s = self._window()
        s._run_windows_session_teardown("WM_QUERYENDSESSION")
        resumed = []

        def resume(window):
            resumed.append((window, window._shutting_down, window.restart_calls))
            raise RuntimeError("boom")
        monkeypatch.setattr(session_lifecycle, "resume_owed_saves", resume)
        timers[0].run()
        assert resumed == [(s, False, 0)] and s.restart_calls == 1

    def test_the_question_alone_does_not_make_it_quit(self, timers):
        """The shutdown can still be cancelled then."""
        s = self._window()
        s._run_windows_session_teardown("WM_QUERYENDSESSION")
        assert [timer.seconds for timer in timers] == [s._END_SESSION_UNSTICK_SECONDS]

    def test_it_is_later_than_windows_own_limit_and_sooner_than_the_recovery(self):
        assert (MainWindow._WINDOWS_SHUTDOWN_BUDGET + 1 < MainWindow._SESSION_END_EXIT_SECONDS
                < MainWindow._END_SESSION_UNSTICK_SECONDS)


class TestSelfHealingUnstick:
    def test_flag_clears_itself_if_process_is_still_running_later(self):
        s = _Stub()
        s._run_windows_session_teardown("WM_QUERYENDSESSION")
        assert s._shutting_down is True

        # Give the background threading.Timer time to fire (armed for
        # _END_SESSION_UNSTICK_SECONDS = 0.05s on the stub).
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and s._shutting_down:
            time.sleep(0.01)

        assert s._shutting_down is False, (
            "a Windows shutdown that never actually completed must not leave "
            "logout detection permanently disabled for the rest of the session"
        )

    def test_unstick_puts_wppconnect_back(self):
        """The unstick timer can only ever fire in a process that outlived the
        shutdown, i.e. one another app cancelled. The teardown already ran at
        WM_QUERYENDSESSION and killed Node, and nothing else in the app restarts
        a dead Node PROCESS -- the health checker only re-issues /start-session,
        which needs a server to talk to. Without this the app would sit offline
        until the user relaunched it."""
        s = _Stub()
        s._run_windows_session_teardown("WM_QUERYENDSESSION")

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and s.restart_calls == 0:
            time.sleep(0.01)

        assert s.restart_calls == 1

    def test_unstick_also_clears_the_stale_completion_signal(self):
        """Left set, a LATER genuinely-new teardown's loser would see this
        abandoned attempt's event already set and self-terminate immediately,
        believing that teardown finished when it may still be mid
        _stop_wpp_server()."""
        s = _Stub()
        s._run_windows_session_teardown("WM_QUERYENDSESSION")
        assert s._teardown_complete_event.is_set()

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and s._shutting_down:
            time.sleep(0.01)

        assert not s._teardown_complete_event.is_set()

    def test_a_normal_real_exit_never_needs_the_unstick(self):
        """Sanity check on the assumption the unstick relies on: a real
        shutdown's own teardown budget is nowhere near the 60s production
        default, so in the ordinary case the process is long gone before
        this would ever fire. Guards the constant itself from silently
        shrinking below what a legitimate slow close-session flush needs."""
        assert MainWindow._END_SESSION_UNSTICK_SECONDS >= (
            MainWindow._WPP_GRACEFUL_STOP_SECONDS
            + MainWindow._SHUTDOWN_FLUSH_TIMEOUT
            + MainWindow._TOKEN_PERSIST_GRACE_SECONDS
        )
