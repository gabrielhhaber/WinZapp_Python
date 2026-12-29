"""Quitting every account: one budget for all of them, and a transport that
keeps its deadline. Simulated clocks; the real-pipe tests need Windows."""
import sys
import threading
import time
import uuid

import pytest

from core.quit_peers import (
    DELIVERY_SECONDS, PEERS_BUDGET_SECONDS, RELEASED, UNCONFIRMED, ask_peers_to_quit)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def run(kinds, clock=None):
    """kinds: per account, 'fast' (3 s, confirms), 'slow' (25 s, confirms),
    'silent' (uses its whole timeout, no answer), 'dead' (fails at once),
    'wrong' (answers at once, released False)."""
    clock = clock or Clock()
    asked = []

    def ask(peer, timeout):
        kind = kinds[peer]
        asked.append((peer, round(timeout, 1)))
        spend = {"fast": 3.0, "slow": 25.0, "silent": timeout, "dead": 0.1, "wrong": 0.5}[kind]
        clock.now += min(spend, timeout)
        return kind in ("fast", "slow") and spend <= timeout

    start = clock()
    result = ask_peers_to_quit(list(kinds), ask, clock=clock)
    return result, clock() - start, asked


@pytest.mark.parametrize("count", [1, 2, 5, 10])
def test_healthy_accounts_cost_their_own_time(count):
    result, took, _ = run({f"a{i}": "fast" for i in range(count)})
    assert set(result.values()) == {RELEASED}
    assert took == pytest.approx(3.0 * count)


@pytest.mark.parametrize("count", [1, 2, 5, 10])
def test_silent_accounts_cost_the_budget_plus_a_second_each_for_the_rest(count):
    """Before: 85 s each (850 s for ten). Now: the budget, and a second per account
    that is only handed its request after it was used up."""
    result, took, asked = run({f"a{i}": "silent" for i in range(count)})
    assert took <= PEERS_BUDGET_SECONDS + count * DELIVERY_SECONDS + 0.01
    assert RELEASED not in result.values()
    assert len(asked) == count                        # every account was asked


def test_one_silent_account_does_not_starve_the_healthy_ones_after_it():
    result, took, asked = run({"a": "silent", "b": "fast", "c": "fast"})
    assert result["b"] == result["c"] == RELEASED
    assert asked[0][1] == pytest.approx(30.0)          # 90 s over three: its share, not the 85 s
    assert took <= PEERS_BUDGET_SECONDS


def test_several_silent_accounts_first_still_leave_healthy_ones_asked_and_confirmed():
    kinds = {"s1": "silent", "s2": "silent", "h1": "fast", "h2": "fast"}
    result, took, asked = run(kinds)
    assert result["h1"] == result["h2"] == RELEASED
    assert took <= PEERS_BUDGET_SECONDS


def test_a_lone_account_still_gets_the_whole_single_request_time():
    _, _, asked = run({"a": "silent"})
    assert asked == [("a", 85.0)]                       # as before: 85 s, never 90


def test_time_a_quick_account_does_not_use_goes_to_the_later_ones():
    _, _, asked = run({"a": "fast", "b": "silent", "c": "silent"})
    assert asked[1][1] == pytest.approx((90 - 3) / 2)


def test_after_the_budget_each_remaining_account_is_only_handed_its_request():
    kinds = {f"s{i}": "silent" for i in range(10)}
    _, _, asked = run(kinds)
    assert [timeout for _, timeout in asked[-3:]] == [DELIVERY_SECONDS] * 3


def test_a_mix_of_fast_slow_silent_dead_and_wrong_accounts():
    kinds = {"a": "fast", "b": "dead", "c": "wrong", "d": "slow", "e": "silent", "f": "fast"}
    result, took, asked = run(kinds)
    assert result["a"] == RELEASED and result["b"] == UNCONFIRMED and result["c"] == UNCONFIRMED
    assert result["d"] == RELEASED and result["e"] == UNCONFIRMED and result["f"] == RELEASED
    assert took <= PEERS_BUDGET_SECONDS + 0.01
    assert asked[0][1] <= PEERS_BUDGET_SECONDS            # each gets what is left, never more


def test_a_dead_account_does_not_hold_the_others():
    result, took, _ = run({"a": "dead", "b": "fast", "c": "dead", "d": "fast"})
    assert took < 7 and result["b"] == result["d"] == RELEASED


def test_an_account_that_raises_is_unconfirmed_not_fatal():
    def ask(peer, timeout):
        if peer == "a":
            raise RuntimeError("pipe")
        return True

    assert ask_peers_to_quit(["a", "b"], ask) == {"a": UNCONFIRMED, "b": RELEASED}


def test_no_peers_asks_nobody():
    assert ask_peers_to_quit([], lambda *a: True) == {}


# -- the transport itself (real named pipes, no window, no account) -----------

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="named pipes")


def _pipe_server(global_dir, account, behaviour):
    import ipc
    import win32pipe
    name = ipc._pipe_name(global_dir, account)
    pipe = win32pipe.CreateNamedPipe(
        name, win32pipe.PIPE_ACCESS_DUPLEX,
        win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT,
        1, 65536, 65536, 0, None)
    done = threading.Event()

    def serve():
        import win32file
        try:
            win32pipe.ConnectNamedPipe(pipe, None)
            win32file.ReadFile(pipe, 65536)
            behaviour(pipe, win32file)
        except Exception:
            pass
        finally:
            done.wait(8)
            try:
                win32file.CloseHandle(pipe)
            except Exception:
                pass

    threading.Thread(target=serve, daemon=True).start()
    return done


@windows_only
def test_a_peer_that_answers_once_and_goes_silent_is_given_up_on_at_the_deadline(tmp_path):
    import ipc
    account = uuid.uuid4().hex

    def first_reply_then_silence(pipe, win32file):
        win32file.WriteFile(pipe, b'{"ok": true}\n')
        time.sleep(6)

    done = _pipe_server(str(tmp_path), account, first_reply_then_silence)
    started = time.monotonic()
    try:
        assert ipc.request_quit(str(tmp_path), account, timeout=1.0) is False
    finally:
        done.set()
    assert time.monotonic() - started < 2.5          # before: waited for the 6 s of silence


@windows_only
def test_an_account_still_starting_is_asked_once_its_pipe_appears(tmp_path, monkeypatch):
    """Its lease exists long before its pipe. Giving up after a few seconds left
    it running in the background after Exit. Simulated clock, real pipe."""
    import ipc
    from types import SimpleNamespace
    account, clock, server = uuid.uuid4().hex, Clock(), []

    def sleep(seconds):
        clock.now += seconds
        time.sleep(0.001)
        if clock.now >= 1020.0 and not server:            # 20 s after the first try
            server.append(_pipe_server(
                str(tmp_path), account,
                lambda pipe, f: f.WriteFile(pipe, b'{"ok": true, "released": true}\n')))

    monkeypatch.setattr(ipc, "time", SimpleNamespace(monotonic=clock, sleep=sleep, time=time.time))
    try:
        assert ipc.request_quit(str(tmp_path), account, timeout=85.0) is True
    finally:
        for done in server:
            done.set()


@windows_only
def test_an_account_that_never_gets_a_pipe_is_given_up_on_at_the_deadline(tmp_path):
    import ipc
    started = time.monotonic()
    assert ipc.request_quit(str(tmp_path), uuid.uuid4().hex, timeout=0.4) is False
    assert time.monotonic() - started < 2.0


# -- the Windows session end keeps to its budget --------------------------------

def test_a_budget_clips_the_status_probe_and_the_token_wait_and_skips_the_orphan_sweep(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from main_window.wpp_server import WppServerMixin
    from main_window.session_lifecycle import SessionLifecycleMixin as S
    seen = {"status": None, "token": None, "sweep": 0}

    class Win(WppServerMixin, S):
        _WPP_GRACEFUL_STOP_SECONDS = 10
        _SHUTDOWN_FLUSH_TIMEOUT = 15
        _TOKEN_PERSIST_GRACE_SECONDS = 5.0
        _TOKEN_PERSIST_POLL_SECONDS = 0.05
        token = "sess:abc"
        wpp_server = "http://127.0.0.1"
        wpp_port = 1
        wpp_custom_api = True
        wpp_process = None
        _wa_connected = True
        _shutdown_audit = lambda self, line: None
        def _raw_session_status(self, timeout=10):
            seen["status"] = timeout
            return "CONNECTED"
        def _wait_for_session_flushed(self, token, timeout):
            return True
        def _wait_for_token_persisted(self, token, timeout=None):
            seen["token"] = timeout
            return True
        def _close_orphaned_server_sessions(self):
            seen["sweep"] += 1
        def _uses_neonize(self):
            return False
        def _stop_neonize_bridge(self, force=False):
            pass
    import main_window.wpp_server as module
    monkeypatch.setattr(module, "api_post", lambda *a, **k: SimpleNamespace(status_code=200))
    monkeypatch.setattr(module, "profile_is_local", lambda w: False, raising=False)
    Win()._stop_wpp_server(budget=4.0)
    assert seen["status"] <= 4.0 and seen["token"] <= 4.0 and seen["sweep"] == 0
    seen.update(status=None, token=None)
    Win()._stop_wpp_server()
    assert seen["status"] == 10 and seen["token"] is None and seen["sweep"] == 1


@windows_only
def test_a_peer_that_never_reads_cannot_hold_the_request_past_its_deadline(tmp_path):
    import ipc
    import win32pipe
    account = uuid.uuid4().hex
    pipe = win32pipe.CreateNamedPipe(
        ipc._pipe_name(str(tmp_path), account), win32pipe.PIPE_ACCESS_DUPLEX,
        win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT,
        1, 65536, 65536, 0, None)
    done = threading.Event()

    def frozen():
        try:
            win32pipe.ConnectNamedPipe(pipe, None)
            done.wait(8)                       # connected, never reads: a hung process
        except Exception:
            pass

    thread = threading.Thread(target=frozen, daemon=True)
    thread.start()
    started = time.monotonic()
    try:
        assert ipc.request_quit(str(tmp_path), account, timeout=1.0) is False
    finally:
        done.set()
        thread.join(3)
        import win32file
        win32file.CloseHandle(pipe)
    assert time.monotonic() - started < 3.0      # before: blocked in FlushFileBuffers
