"""Findings of the shutdown audit (docs/reference/exit-timeouts.md).

What each test proves is said in its own docstring; none starts a process, a
window or a timer, and none touches the network.
"""

import threading
import time
from types import SimpleNamespace

import pytest

import connection_state as cs
from main_window import exit_silence, window_lifecycle
from main_window.session_lifecycle import SessionLifecycleMixin
from main_window.window_lifecycle import WindowLifecycleMixin, first_time
from tests.god_modules import patch_main_global
from tests.test_exit_closes_calls import _teardown_window


# -- a Neonize account that stays unlinked or banned does not hold the exit for 15 s ----

def test_the_states_the_bridge_leaves_after_a_close_are_closed_without_a_browser():
    for status in ("CLOSED", "DESTROYED", "notLogged", "terminalFailure"):
        assert cs.session_closed_after_flush(status, browserless=True) is True
    for status in (None, "", "CONNECTED", "INITIALIZING", "QRCODE", "CLOSING"):
        assert cs.session_closed_after_flush(status, browserless=True) is False


def test_for_wppconnect_not_logged_is_a_live_browser_and_still_not_flushed():
    assert cs.session_closed_after_flush("notLogged") is False
    assert cs.session_closed_after_flush("terminalFailure") is False


def _flush_wait(monkeypatch, status, neonize):
    """_wait_for_session_flushed on a fake clock: (result, seconds waited, polls)."""
    clock = SimpleNamespace(now=0.0)
    polls = []

    def get(url, **kwargs):
        polls.append(clock.now)
        return SimpleNamespace(status_code=200, json=lambda: {"status": status})

    stub = SimpleNamespace(wpp_server="http://synthetic.invalid", wpp_port=6300,
                           _SHUTDOWN_FLUSH_POLL=0.3, _SHUTDOWN_FLUSH_TIMEOUT=15.0,
                           _shutdown_audit=lambda line: None,
                           _uses_neonize=lambda: neonize)
    patch_main_global(monkeypatch, "api_get", get)
    patch_main_global(monkeypatch, "time", SimpleNamespace(
        monotonic=lambda: clock.now,
        sleep=lambda delay: setattr(clock, "now", clock.now + delay)))
    result = SessionLifecycleMixin._wait_for_session_flushed(stub, "name:key")
    return result, clock.now, len(polls)


@pytest.mark.parametrize("status", ["notLogged", "terminalFailure"])
def test_an_unlinked_neonize_account_is_flushed_at_the_first_answer(monkeypatch, status):
    """Before: the poll never saw CLOSED and used the whole 15 s on every exit."""
    result, waited, polls = _flush_wait(monkeypatch, status, neonize=True)
    assert (result, waited, polls) == (True, 0.0, 1)


def test_the_same_status_still_uses_the_whole_wait_with_wppconnect(monkeypatch):
    result, waited, _ = _flush_wait(monkeypatch, "notLogged", neonize=False)
    assert result is False and waited >= 15.0


# -- Neonize writes no token file: no wait for it ------------------------------------

@pytest.mark.parametrize("neonize, waited", [(True, 0.0), (False, 5.0)])
def test_neonize_does_not_wait_for_a_token_file(monkeypatch, tmp_path, neonize, waited):
    """A token dir left in the environment by an earlier Node run made every
    Neonize exit with a connected session wait the whole 5 s for a file the
    bridge never writes."""
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setenv("WINZAPP_TOKEN_STORE_DIR", str(tmp_path))
    patch_main_global(monkeypatch, "time", SimpleNamespace(
        monotonic=lambda: clock.now,
        sleep=lambda delay: setattr(clock, "now", clock.now + delay)))
    stub = SimpleNamespace(_TOKEN_PERSIST_GRACE_SECONDS=5.0, _TOKEN_PERSIST_POLL_SECONDS=0.2,
                           _uses_neonize=lambda: neonize)
    found = SessionLifecycleMixin._wait_for_token_persisted(stub, "sess:abc")
    assert found is neonize
    assert clock.now == pytest.approx(waited, abs=0.3)


# -- an exit asked for twice runs once ------------------------------------------------

class _SyncThread:
    started = []

    def __init__(self, target=None, **kwargs):
        self.target = target

    def start(self):
        _SyncThread.started.append(self.target)
        self.target()


def _exit_stub(did):
    return SimpleNamespace(
        _QUIT_HARD_DEADLINE_SECONDS=150.0, _TEARDOWN_OWNED_ELSEWHERE_WAIT_SECONDS=80.0,
        _teardown_complete_event=threading.Event(), Hide=lambda: did.append("hide"),
        _perform_shutdown=lambda: did.append("teardown") or True,
        _purge_account_if_requested=lambda: did.append("purge"),
        _terminate_process=lambda: did.append("terminate"))


def test_a_second_real_exit_starts_nothing(monkeypatch):
    """Two threads would each arm a 150 s deadline, and the second one's end of
    the process could come while the first was still removing the account."""
    did, armed = [], []
    _SyncThread.started = []
    monkeypatch.setattr(window_lifecycle, "_arm_hard_exit",
                        lambda seconds, reason, audit=None: armed.append(reason))
    monkeypatch.setattr(window_lifecycle, "threading",
                        SimpleNamespace(Thread=_SyncThread, Lock=threading.Lock,
                                        Timer=threading.Timer))
    monkeypatch.setattr(exit_silence.wx, "CallAfter", lambda fn, *a: None)
    window = _exit_stub(did)
    WindowLifecycleMixin.real_exit(window)
    WindowLifecycleMixin.real_exit(window)
    WindowLifecycleMixin.real_exit(window)
    assert did == ["hide", "teardown", "purge", "terminate"]
    assert armed == ["quit did not finish"]
    assert len(_SyncThread.started) == 1


def test_the_account_is_removed_once_however_many_paths_get_there(monkeypatch):
    import account_removal
    removed = []
    monkeypatch.setattr(account_removal, "purge_account",
                        lambda registry, gd, account, deleter: removed.append(account))
    window = SimpleNamespace(_purge_account_on_exit="a1", registry=None, global_dir="g",
                             _stop_neonize_bridge=lambda force=False: removed.append("bridge"))
    WindowLifecycleMixin._purge_account_if_requested(window)
    WindowLifecycleMixin._purge_account_if_requested(window)
    assert removed == ["a1", "bridge"]


def test_first_time_is_true_once_per_window_and_name_even_from_threads():
    window, wins = SimpleNamespace(), []
    gate = threading.Barrier(8)

    def ask():
        gate.wait()
        wins.append(first_time(window, "_flag"))

    threads = [threading.Thread(target=ask) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert wins.count(True) == 1
    assert first_time(window, "_other") is True


# -- the whisper.cpp server ends with the exit, and none is started after it ----------

def test_the_exit_ends_the_whisper_cpp_server_and_starts_no_other(monkeypatch):
    from core.transcription import errors, whisper_cpp_server as server
    stopped = []
    resident = SimpleNamespace(stop=lambda: stopped.append(True))
    monkeypatch.setattr(server, "_current", resident)
    monkeypatch.setattr(server, "_closing", False)
    monkeypatch.setattr(server.sys, "platform", "win32")
    assert server.stop_for_exit() is True
    assert stopped == [True] and server._current is None
    assert server.stop_for_exit() is False
    made = []
    with pytest.raises(errors.TranscriptionError) as refused:
        server.transcribe(None, "a.wav", None, server_factory=lambda c: made.append(c))
    assert refused.value.code == errors.CANCELLED and made == []


def test_the_exit_does_not_wait_for_a_request_in_flight(monkeypatch):
    from core.transcription import whisper_cpp_server as server
    monkeypatch.setattr(server, "_current", SimpleNamespace(stop=lambda: None))
    monkeypatch.setattr(server, "_closing", False)
    assert server._lock.acquire(blocking=False)         # a transcription running
    try:
        started = time.monotonic()
        assert server.stop_for_exit() is True
        assert time.monotonic() - started < 1.0
    finally:
        server._lock.release()


def _run_teardown(monkeypatch):
    """The real _perform_shutdown on a stub; the steps in the order they ran."""
    window, order = _teardown_window()
    window.stop_transcription_runs = lambda: order.append("runs")
    monkeypatch.setattr(window_lifecycle, "save_drafts_before_exit", lambda w: order.append("drafts"))
    monkeypatch.setattr(window_lifecycle, "run_teardown_step_on_ui_thread",
                        lambda step, timeout=None: step())
    monkeypatch.setattr(window_lifecycle.wx, "CallAfter", lambda step, *args: step(*args))
    from core import model_process
    from core.cuda_components import noise_worker_host
    from core.transcription import probe_worker
    for module, name in ((noise_worker_host, "noise"), (probe_worker, "probe"), (model_process, "model")):
        monkeypatch.setattr(module, "stop_for_exit", lambda name=name: order.append(name))
    assert WindowLifecycleMixin._perform_shutdown(window) is True
    return order


def test_what_the_user_wrote_is_saved_before_any_helper_process_is_waited_for(monkeypatch):
    """A graphics driver may hold a killed process for seconds, and Windows may
    end the session meanwhile."""
    from core.transcription import whisper_cpp_server
    ended = []
    monkeypatch.setattr(whisper_cpp_server, "stop_for_exit", lambda: ended.append(True))
    order = _run_teardown(monkeypatch)
    assert ended == [True]
    steps = [step for step in order if step in
             ("runs", "settings", "drafts", "saves", "noise", "probe", "model", "wpp", "db")]
    assert steps == ["runs", "settings", "drafts", "saves", "noise", "probe", "model",
                     "wpp", "saves", "drafts", "db"]


def test_the_whisper_server_ends_between_the_first_writes_and_the_node(monkeypatch):
    from core.transcription import whisper_cpp_server
    from main_window import exit_helpers
    order = []
    monkeypatch.setattr(whisper_cpp_server, "stop_for_exit", lambda: order.append("whisper"))
    real = exit_helpers.stop_helper_processes
    monkeypatch.setattr(window_lifecycle, "stop_helper_processes",
                        lambda: (real(), order.append("helpers")))
    _run_teardown(monkeypatch)
    assert order == ["whisper", "helpers"]


def test_an_exit_does_not_load_the_whisper_server_to_stop_it(monkeypatch):
    import sys
    name = "core.transcription.whisper_cpp_server"
    monkeypatch.delitem(sys.modules, name, raising=False)
    _run_teardown(monkeypatch)
    assert name not in sys.modules


def test_a_helper_that_fails_to_end_does_not_keep_the_next_one(monkeypatch):
    from core import model_process
    from core.cuda_components import noise_worker_host
    from core.transcription import probe_worker
    from main_window import exit_helpers
    ended = []

    def broken():
        raise OSError("driver")
    monkeypatch.setattr(noise_worker_host, "stop_for_exit", broken)
    monkeypatch.setattr(probe_worker, "stop_for_exit", lambda: ended.append("probe"))
    monkeypatch.setattr(model_process, "stop_for_exit", lambda: ended.append("model"))
    exit_helpers.stop_helper_processes()
    assert ended == ["probe", "model"]


def test_an_exit_with_no_thread_to_be_had_still_ends(monkeypatch):
    """The mark of real_exit is set by then: an exception would leave a hidden
    process that holds the account and hears no second request."""
    class _NoThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    did = []
    monkeypatch.setattr(window_lifecycle, "threading",
                        SimpleNamespace(Thread=_NoThread, Timer=_NoThread, Lock=threading.Lock))
    monkeypatch.setattr(exit_silence.wx, "CallAfter", lambda fn, *a: None)
    WindowLifecycleMixin.real_exit(_exit_stub(did))
    assert did == ["hide", "teardown", "purge", "terminate"]


def test_a_request_the_exit_stopped_midway_is_cancelled_not_sent_to_whisper_cli(monkeypatch):
    from core.transcription import errors, whisper_cpp_server as ws

    monkeypatch.setattr(ws.sys, "platform", "win32")

    class Server:
        config = "c"

        def alive(self):
            return True

        def stop(self):
            pass

        def transcribe(self, *a):
            ws._closing = True          # the exit ran while the request was in flight
            raise ws.ServerUnavailable("worker ended")

    monkeypatch.setattr(ws, "_current", Server())
    with pytest.raises(errors.TranscriptionError) as caught:
        ws.transcribe("c", "a.wav", "en")
    assert caught.value.code == errors.CANCELLED


def test_a_server_the_exit_stopped_while_it_loaded_is_cancelled_not_sent_to_whisper_cli(monkeypatch):
    from core.transcription import errors, whisper_cpp_server as ws

    monkeypatch.setattr(ws.sys, "platform", "win32")
    monkeypatch.setattr(ws, "_closing", False)
    monkeypatch.setattr(ws, "_current", None)

    class Server:
        def __init__(self, config):
            self.config = config

        def wait_until_ready(self, should_cancel=None):
            ws._closing = True          # the exit killed the server while it loaded
            raise ws.ServerUnavailable("exited while loading: ")

    with pytest.raises(errors.TranscriptionError) as caught:
        ws.transcribe("c", "a.wav", "en", server_factory=Server)
    assert caught.value.code == errors.CANCELLED
    assert ws._current is None
