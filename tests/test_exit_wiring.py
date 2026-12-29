"""Every way out reaches the common exit code, with the right waits.

docs/reference/exit-silence.md. The real methods run on stub windows: no window,
no account, no real timer that could end this process (_arm_hard_exit is always
replaced)."""

import pathlib
import sys
import threading
import time
from types import SimpleNamespace

import pytest

import ipc
from core import quit_peers
from main_window import chats_store, exit_silence, window_chrome, window_lifecycle
from main_window.calls import CallsMixin
from main_window.window_chrome import WindowChromeMixin
from main_window.window_lifecycle import WindowLifecycleMixin


@pytest.fixture
def armed(monkeypatch):
    """The hard exits asked for, as (seconds, reason). None is ever started."""
    asked = []
    monkeypatch.setattr(window_lifecycle, "_arm_hard_exit",
                        lambda seconds, reason, audit=None: asked.append((seconds, reason)))
    monkeypatch.setattr(window_chrome, "confirm_exit_with_unsent", lambda window: True)
    monkeypatch.setattr(ipc, "request_recording", lambda gd, other, timeout=None: False)
    monkeypatch.setattr(exit_silence.wx, "CallAfter", lambda fn, *a: fn(*a))
    monkeypatch.setattr(time, "sleep", lambda s: None)
    return asked


@pytest.fixture
def peers(monkeypatch):
    """Two other running accounts; the requests they get, as (account, timeout)."""
    import node_coord
    asked = []
    monkeypatch.setattr(node_coord, "live_node_leases",
                        lambda gd, is_alive=None, timeout=None:
                        [{"account_id": a} for a in ("me", "b", "c")])
    monkeypatch.setattr(ipc, "request_recording", lambda gd, other, timeout=None: False)
    monkeypatch.setattr(ipc, "request_quit",
                        lambda gd, other, timeout=None: asked.append((other, timeout)) or True)
    return asked


class _Window(WindowChromeMixin):
    """What the ways out use of MainWindow."""
    _QUIT_HARD_DEADLINE_SECONDS = 150.0

    def __init__(self, **extra):
        self.global_dir, self.account_id, self.account_name = "gd", "me", "Me"
        self.did, self.ended = [], threading.Event()
        self.i18n = SimpleNamespace(t=lambda key: key)
        self.registry = SimpleNamespace(list=lambda: [{"id": "me"}, {"id": "b"}])
        self.sound_system = SimpleNamespace(silence_for_exit=lambda: self.did.append("silence"))
        vars(self).update(extra)

    def output(self, *a, **k):
        pass

    def Hide(self):
        self.did.append("hide")

    def real_exit(self):
        self.did.append("real_exit")
        self.ended.set()


# -- quitting every account ---------------------------------------------------

def test_the_exit_asks_every_peer_with_a_share_of_the_time_and_then_ends(armed, peers):
    window = _Window()
    window.quit_all_accounts()
    assert window.ended.wait(5)
    assert window.did == ["silence", "hide", "real_exit"]
    assert [account for account, _ in peers] == ["b", "c"]
    assert peers[0][1] == pytest.approx(quit_peers.PEERS_BUDGET_SECONDS / 2, abs=1.0)


def test_the_walk_of_the_peers_has_a_forced_end(armed, peers):
    window = _Window()
    window.quit_all_accounts()
    assert window.ended.wait(5)
    assert [seconds for seconds, _ in armed] == [quit_peers.PEERS_BUDGET_SECONDS + 150.0]


def test_a_second_exit_starts_nothing(armed, peers, monkeypatch):
    window = _Window(_exit_requested=True)
    monkeypatch.setattr(window_chrome, "confirm_exit_with_unsent",
                        lambda w: pytest.fail("asked again"))
    window.quit_all_accounts()
    assert window.did == [] and peers == [] and armed == []


def test_closing_one_account_silences_before_the_hand_over(armed, monkeypatch):
    import account_launcher
    window = _Window(_other_running_account_ids=lambda: ["b"])
    monkeypatch.setattr(account_launcher, "switch_to_account",
                        lambda gd, target: window.did.append("switch " + target))
    window._close_current_account()
    assert window.ended.wait(5)
    assert window.did == ["silence", "hide", "switch b", "real_exit"]


# -- the time a teardown may take -----------------------------------------------

def test_a_peer_teardown_fits_in_the_time_the_listener_waits():
    """The sum in ipc.py, from the constants themselves."""
    from core.message_queue import MessageQueue
    from main import MainWindow as M
    database_close, taskkill = 12, 2

    def flush(round_wait, queue_wait):
        return round_wait + queue_wait + min(3.0, queue_wait)

    total = (MessageQueue._STOP_DRAIN_SECONDS + M._SELF_RESTART_YIELD_SECONDS
             + M._WPP_GRACEFUL_STOP_SECONDS + M._SHUTDOWN_FLUSH_TIMEOUT
             + M._TOKEN_PERSIST_GRACE_SECONDS + taskkill + database_close
             + flush(chats_store.SESSION_END_ROUND_WAIT_SECONDS,
                     chats_store.EARLY_FLUSH_QUEUE_WAIT_SECONDS)
             + flush(chats_store.FLUSH_ROUND_WAIT_SECONDS, chats_store.FLUSH_QUEUE_WAIT_SECONDS))
    assert total < ipc._QUIT_RELEASE_POLL_SECONDS < quit_peers.MAX_ONE_SECONDS


# -- the call -----------------------------------------------------------------

def _call_window(**extra):
    window = _Window(_active_voice_call={"call_id": "c1"}, _call_audio_session=object(), **extra)
    window.stopped = threading.Event()
    window._stop_voice_call_audio = lambda: (
        window.did.append(threading.get_ident()), window.stopped.set())
    return window


def test_a_call_ends_with_the_confirmation_and_not_after_the_other_accounts(armed, peers, monkeypatch):
    window = _call_window()
    during = []
    monkeypatch.setattr(ipc, "request_quit",
                        lambda gd, other, timeout=None: during.append(window.stopped.wait(5)) or True)
    window.quit_all_accounts()
    assert window.ended.wait(5)
    assert during == [True, True]
    assert threading.get_ident() not in window.did          # closing a device can block


def test_without_a_call_no_call_is_stopped(armed):
    window = _call_window()
    window._active_voice_call = window._call_audio_session = None
    exit_silence.silence_for_exit(window)
    assert not window.stopped.wait(0.05)


def test_two_stops_at_once_close_the_session_once(monkeypatch):
    """The confirmed exit and the teardown both stop the call."""
    monkeypatch.setattr("main_window.calls.stop_call_translation", lambda w: False)
    for name in ("retire_media_epoch", "stop_call_tone", "stop_call_captions", "stop_call_desktop_audio"):
        monkeypatch.setattr("main_window.calls." + name, lambda *a, **k: None)
    both, closed = threading.Barrier(2, timeout=5), []
    window = SimpleNamespace(
        _call_audio_session=SimpleNamespace(stop=lambda notify_bridge: closed.append(notify_bridge)),
        _active_voice_call={}, _call_audio_stop_timer=None,
        _stop_incoming_call_audio_monitor=lambda: None,
        _stop_call_camera=lambda reset_availability: None)
    take = CallsMixin._take_call_audio_session

    def together(self):
        both.wait()         # both have read the session before either takes it
        return take(self)

    monkeypatch.setattr(CallsMixin, "_take_call_audio_session", together)
    threads = [threading.Thread(target=CallsMixin._stop_voice_call_audio, args=(window,)) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert closed == [True]


def test_the_ringing_monitor_is_left_to_the_worker_thread(armed):
    seen = []
    window = _Window(stop_all_incoming_call_alerts=lambda **k: seen.append(k))
    exit_silence.silence_for_exit(window)
    assert seen == [{"keep_audio_monitor": True}]


# -- the teardown ---------------------------------------------------------------

def test_the_teardown_silences_and_flushes_early_with_short_waits(monkeypatch):
    from tests.test_exit_closes_calls import _teardown_window
    monkeypatch.setattr(window_lifecycle, "save_drafts_before_exit", lambda w: None)
    monkeypatch.setattr(window_lifecycle, "run_teardown_step_on_ui_thread", lambda fn, timeout=None: fn())
    monkeypatch.setattr(window_lifecycle.wx, "CallAfter", lambda fn, *a: None)
    window, _order = _teardown_window()
    steps = []
    window._flush_pending_debounced_saves = lambda *waits: steps.append(waits)
    window._stop_wpp_server = lambda: steps.append("wpp")
    assert WindowLifecycleMixin._perform_shutdown(window) is True
    assert window._exit_requested is True                # a quit that came by IPC or Ctrl+C
    assert steps == [(3.0, 1.0), "wpp", ()]


@pytest.mark.parametrize("waits, drained, writes", [((), 5.0, 3.0), ((3.0, 1.0), 1.0, 1.0)])
def test_the_flush_waits_no_longer_than_asked_for_each_queue(waits, drained, writes):
    seen = {}
    window = SimpleNamespace(
        _identity_writer=SimpleNamespace(drain=lambda t: seen.setdefault("drain", t) or True, pending=0),
        _save_timer_lock=threading.Lock(), _save_timer=SimpleNamespace(cancel=lambda: None),
        _do_save=lambda final, round_wait: seen.setdefault("round", round_wait),
        db=SimpleNamespace(wait_for_event_writes=lambda timeout: seen.setdefault("writes", timeout)),
        _flush_pending_settings_save=lambda: None)
    WindowLifecycleMixin._flush_pending_debounced_saves(window, *waits)
    assert seen == {"drain": drained, "round": waits[0] if waits else 6.0, "writes": writes}


# -- the updater asks the same way ----------------------------------------------

def _updater(monkeypatch):
    import updater
    import update_coord
    monkeypatch.setattr(update_coord, "other_live_leases", lambda gd: [])
    monkeypatch.setattr(update_coord, "peer_pids", lambda *a: [])
    monkeypatch.setattr(updater.wx, "CallAfter", lambda *a, **k: None)
    return updater.UpdateProgressDialog, SimpleNamespace(
        _coord=lambda: ("gd", "me"), _status_label=SimpleNamespace(SetLabel=None),
        _main_window=SimpleNamespace(i18n=SimpleNamespace(t=lambda key: key)),
        _handoff=SimpleNamespace(cancelled=threading.Event()))


def test_the_updater_gives_each_account_its_share(monkeypatch, peers):
    dialog, stub = _updater(monkeypatch)
    dialog._quit_other_accounts(stub)
    assert [account for account, _ in peers] == ["b", "c"]
    assert peers[0][1] == pytest.approx(quit_peers.PEERS_BUDGET_SECONDS / 2, abs=1.0)


def test_the_updater_asks_nobody_after_cancel(monkeypatch, peers):
    dialog, stub = _updater(monkeypatch)
    real = ipc.request_quit
    monkeypatch.setattr(ipc, "request_quit", lambda *a, **k: (
        stub._handoff.cancelled.set(), real(*a, **k))[1])
    dialog._quit_other_accounts(stub)
    assert [account for account, _ in peers] == ["b"]


# -- the Windows session end -----------------------------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="taskkill")
@pytest.mark.parametrize("budget, kills, longest", [(4.0, False, 4.0), (None, True, 10.0)])
def test_stopping_node_keeps_to_the_budget(monkeypatch, budget, kills, longest):
    import main_window.wpp_server as module
    seen = {}

    class Window(module.WppServerMixin):
        token, wpp_port, wpp_custom_api, wpp_process = "", 6300, False, None
        _shutdown_audit = lambda self, line: None
        _yield_to_in_progress_self_restart = lambda self: None

        def _find_pid_listening_on_port(self, port, timeout=None):
            seen["lookup"] = timeout
            return 4242

        def _uses_neonize(self):
            return False

        def wait_for_profile_release(self, name, timeout, extra_kill):
            seen["extra_kill"] = extra_kill
            return False

        def _raw_session_status(self, timeout=10):
            return "CLOSED"

        def _wait_for_session_flushed(self, token, timeout):
            return True

        def _wait_for_token_persisted(self, token, timeout=None):
            return True

    Window.token = "sess:abc"
    monkeypatch.setattr(module, "profile_is_local", lambda w: True)
    monkeypatch.setattr(module, "api_post", lambda *a, **k: SimpleNamespace(status_code=200))
    monkeypatch.setattr(module.subprocess, "run",
                        lambda cmd, **kw: seen.update({cmd[0]: kw["timeout"]}))
    Window()._stop_wpp_server(budget=budget)
    assert seen["extra_kill"] is kills
    assert 2.0 <= seen["lookup"] <= longest and 2.0 <= seen["taskkill"] <= longest
    if budget is None:
        assert seen["lookup"] == seen["taskkill"] == 10


# -- decrypted copies left by a crash ----------------------------------------------

def test_a_decrypted_voice_message_has_a_name_the_sweep_knows(tmp_path, monkeypatch):
    import tempfile
    from core import audio_prepare
    from core.transcription import temp_sweep
    source = tmp_path / "in.enc"
    source.write_bytes(b"x")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(audio_prepare, "decrypt_bytes", lambda data, key: b"OggS")
    made = audio_prepare.prepare_audio(str(source), ".ogg", None, lambda: None)
    name = pathlib.Path(made.path).name
    assert name.startswith("winzapp-audio-") and name.startswith(temp_sweep.PREFIXES)


def test_media_decrypted_for_the_viewer_has_a_name_the_sweep_knows(tmp_path, monkeypatch):
    import tempfile
    from unittest.mock import MagicMock
    from core.transcription import temp_sweep
    from ui import media_viewer
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    delivered, done = [], threading.Event()
    monkeypatch.setattr(media_viewer.wx, "CallAfter",
                        lambda fn, *a: (delivered.append(a), done.set()))
    item = {"loader": lambda: b"image", "extension": ".jpg", "kind": "image"}
    viewer = MagicMock(items=[item], _loading_generation=0, _loaded_paths={}, _cleaned_up=False)
    viewer._current_item.return_value = item
    media_viewer.MediaViewerDialog._show_item(viewer, 0)
    assert done.wait(5)
    path = pathlib.Path(delivered[0][3])
    assert path.parent == tmp_path and path.name.startswith("winzapp-media-")
    assert path.name.startswith(temp_sweep.PREFIXES)
