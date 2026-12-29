"""Nothing on a quit path may block the wx main thread.

This is the accessibility invariant, not a performance nicety: a blocked
message loop repaints nothing and pumps no accessibility events, so a
screen-reader user gets total silence on a window Windows has already tagged
"Not Responding" — and their reasonable next move is the force-kill that
corrupts the session (see CLAUDE.md on shutdown_audit.log).

PR #141 raised every teardown budget for good reasons — an in-flight send
drain, a yield to a self-restart, a token-persist wait, a peer's whole
graceful teardown — which turned three paths that were merely slow into ones
that can freeze a window for a minute or more:

  * quit_all_accounts() asks each peer account to quit SEQUENTIALLY, and
    request_quit()'s default went from 10s to 85s. Three peers = 255s.
  * _ipc_quit() runs the full teardown, and the IPC listener dispatched it
    with wx.CallAfter — i.e. onto the main thread of an account that is not
    even the one the user asked to quit.
  * Connect._wait_for_pairing_startup_settled() polls for up to 30s and was
    called inline from the dialog's close handlers.
"""

import inspect
from types import SimpleNamespace

from main import MainWindow


class TestQuitAllAccounts:
    def test_the_peers_are_asked_from_a_worker_thread(self, monkeypatch):
        """request_quit() inline on the wx main thread froze this window for
        minutes: its default timeout is 85 s, for each peer."""
        import node_coord
        from core import quit_peers
        from main_window import window_chrome
        did, handed = [], []
        monkeypatch.setattr(window_chrome, "silence_for_exit", lambda window: None)
        monkeypatch.setattr(window_chrome, "arm_exit_before_real_exit", lambda window: None)
        monkeypatch.setattr(window_chrome, "start_exit_thread",
                            lambda work, name: handed.append(work))
        monkeypatch.setattr(window_chrome.wx, "CallAfter", lambda step: step())
        monkeypatch.setattr(node_coord, "live_node_leases",
                            lambda *a, **k: [{"account_id": "me"}, {"account_id": "other"}])
        monkeypatch.setattr(quit_peers, "ask_peers_to_quit",
                            lambda others, ask: did.append(others))
        window = SimpleNamespace(global_dir="g", account_id="me", Hide=lambda: did.append("hide"),
                                 real_exit=lambda: did.append("exit"))
        MainWindow.quit_all_accounts(window, confirmed=True)
        assert did == ["hide"] and len(handed) == 1
        handed[0]()
        assert did == ["hide", ["other"], "exit"]

    def test_it_still_exits_when_there_are_no_peers_to_ask(self):
        """The early-out path (no account/global_dir) must reach real_exit()
        directly — deferring it to a thread that never starts would leave the
        app running after the user clicked Exit."""
        src = inspect.getsource(MainWindow.quit_all_accounts)
        assert "self.real_exit()" in src

    def test_the_docstring_no_longer_promises_a_short_wait(self):
        """It used to claim "an unresponsive peer never blocks our exit",
        which stopped being true the moment the timeout became 85s."""
        doc = MainWindow.quit_all_accounts.__doc__ or ""
        assert "never blocks our exit" not in doc


class TestIpcQuit:
    def test_the_listener_does_not_marshal_quit_onto_the_wx_thread(self):
        src = inspect.getsource(MainWindow._start_ipc_listener)
        # activate() is a genuine UI action and must stay on the wx thread.
        assert "wx.CallAfter(self._ipc_activate" in src
        assert "wx.CallAfter(self._ipc_quit)" not in src, (
            "_ipc_quit() runs the whole graceful teardown; on the wx thread "
            "it freezes THIS account's window while a different account quits"
        )
        assert "threading.Thread(" in src

    def test_real_exit_documents_the_same_rule(self):
        doc = MainWindow.real_exit.__doc__ or ""
        assert "_ipc_quit" in doc


class TestStopWppServerDocstring:
    def test_it_names_every_main_thread_caller(self):
        """The docstring is the only thing telling the next person which
        callers are deliberate exceptions. It claimed there was exactly one
        while _on_end_session() was a second."""
        doc = MainWindow._stop_wpp_server.__doc__ or ""
        assert "_update_wpp_server" in doc
        assert "_on_end_session" in doc
