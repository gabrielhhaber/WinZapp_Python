"""After an exit is confirmed no call may be answered, rung or given audio.

Behavioural: the real methods run on a stub window that records what they start.
"""
from types import SimpleNamespace

import pytest

from main_window.calls import CallsMixin
from main_window.call_hotkeys import CallHotkeysMixin
from main_window.exit_silence import calls_closed, silence_for_exit


def _window(**extra):
    log = []
    window = SimpleNamespace(
        _active_voice_call=None, _incoming_call_details={"c1": {"can_answer": True}},
        _active_incoming_calls={"c1": "x@s.whatsapp.net"}, _incoming_call_dialogs={},
        _incoming_call_watchdogs={}, _call_audio_session=None, _call_ring_audio_session=None,
        call_incoming_sound=SimpleNamespace(play=lambda: log.append("ring"), stop=lambda: log.append("ring stopped")),
        i18n=SimpleNamespace(t=lambda k: k), output=lambda *a, **k: log.append("spoken"),
        sound_system=None, _normalize_jid=lambda j: j, log=log,
    )
    for name, value in extra.items():
        setattr(window, name, value)
    window._build_call_audio_session = lambda: log.append("device opened") or (SimpleNamespace(start_output_only=lambda **k: None), "n")
    return window


def _confirm_exit(window, monkeypatch):
    import main_window.exit_silence as module
    monkeypatch.setattr(module.wx, "CallAfter", lambda fn, *a: fn(*a))
    window.stop_all_incoming_call_alerts = lambda **k: window.log.append("alerts closed")
    silence_for_exit(window)


def test_an_unconfirmed_exit_leaves_calls_alone():
    assert calls_closed(_window()) is False


def test_a_vetoed_windows_shutdown_does_not_close_calls():
    assert calls_closed(_window(_shutting_down=True)) is False


def test_nothing_that_starts_a_call_runs_after_the_exit(monkeypatch):
    window = _window()
    _confirm_exit(window, monkeypatch)
    window.log.clear()
    started = []
    window._show_incoming_call_dialog_real = None
    window.restore_window = lambda: started.append("restored")
    # a late ringing event from the bridge
    CallsMixin.on_incoming_call_event(window, {"id": "c2", "peerJid": "y@s.whatsapp.net", "state": "INCOMING_RING"})
    assert window._active_incoming_calls == {"c1": "x@s.whatsapp.net"}
    # the answer button of a dialog that was still open, and the answer key
    CallsMixin.accept_incoming_call(window, "c1")
    CallHotkeysMixin._answer_call_from_hotkey(window)
    # an audio session, a ringing monitor, a new dialog, a new outgoing call
    assert CallsMixin._start_voice_call_audio(window, "c1", {}) is False
    assert CallsMixin._start_incoming_call_audio_monitor(window, "c1") is False
    CallsMixin._show_incoming_call_dialog(window, "c1", "ringing")
    CallsMixin._start_call(window, "z@s.whatsapp.net", "Z", is_video=False, is_group=False)
    assert "ring" not in window.log and "device opened" not in window.log and "spoken" not in window.log
    assert started == []
    assert window._active_voice_call is None


def test_the_exit_takes_the_open_call_dialogs_away(monkeypatch):
    window = _window()
    _confirm_exit(window, monkeypatch)
    assert "alerts closed" in window.log


def test_a_recording_cannot_start_after_the_exit(monkeypatch):
    from ui.conversation_panel.voice_recording import VoiceRecordingMixin
    window = _window()
    _confirm_exit(window, monkeypatch)
    started = []
    panel = SimpleNamespace(_is_recording=False, _recording_starting=False, main_window=window,
                            _start_voice_recording=lambda: started.append(1))
    VoiceRecordingMixin.on_record_voice_message(panel, None)
    assert started == []
    window._exit_requested = False
    VoiceRecordingMixin.on_record_voice_message(panel, None)
    assert started == [1]


# -- one failing teardown step never stops the others ------------------------

def _teardown_window(failing=None, order=None):
    """A stub window for the real _perform_shutdown: every step records itself."""
    import threading
    order = order if order is not None else []

    def step(name):
        def run(*a, **k):
            order.append(name)
            if name == failing:
                raise RuntimeError("boom")
        return run

    window = SimpleNamespace(
        _teardown_started_lock=threading.Lock(), _teardown_complete_event=threading.Event(),
        _stop_voice_call_audio=step("call audio"), _stop_away=step("away"),
        _stop_default_output_follow=step("follow"), _stop_wpp_server=step("wpp"),
        _flush_pending_debounced_saves=step("saves"), _write_pending_settings_file=step("settings"),
        message_queue=SimpleNamespace(stop=step("queue")),
        _update_checker=SimpleNamespace(stop=step("updater")),
        db=SimpleNamespace(close=step("db")), sound_system=SimpleNamespace(release_retry_stream=lambda: None),
        _online_presence_sender=SimpleNamespace(submit=step("presence")),
        _release_call_hotkeys=step("keys"), call_incoming_sound=SimpleNamespace(stop=step("ring")),
        cancel_transcription_background=step("transcription"),
        _shutdown_audit=lambda line: None,
    )
    return window, order


@pytest.mark.parametrize("failing", ["away", "follow", "queue", "updater", "wpp", "saves", "presence", "transcription", "call audio",
                                     "keys", "ring"])
def test_a_failing_step_does_not_skip_the_database_close(failing, monkeypatch):
    import main_window.window_lifecycle as lifecycle
    monkeypatch.setattr(lifecycle, "save_drafts_before_exit", lambda w: None)
    monkeypatch.setattr(lifecycle, "run_teardown_step_on_ui_thread", lambda fn, timeout=None: fn())
    monkeypatch.setattr(lifecycle.wx, "CallAfter", lambda fn, *a: fn(*a))
    window, order = _teardown_window(failing)
    assert lifecycle.WindowLifecycleMixin._perform_shutdown(window) is True
    assert "call audio" in order        # also when letting go of the call keys failed
    assert order[-1] == "db" and "wpp" in order and "saves" in order, order
    assert window._teardown_complete_event.is_set()


def test_the_ipc_quit_still_ends_the_process_when_the_teardown_raises(monkeypatch):
    import threading
    import main_window.window_chrome as chrome
    import main_window.window_lifecycle as lifecycle
    armed = []
    monkeypatch.setattr(lifecycle, "_arm_hard_exit", lambda *a, **k: armed.append(a))
    monkeypatch.setattr(chrome.time, "sleep", lambda s: None)
    ended = []

    def broken():
        raise RuntimeError("boom")

    window = SimpleNamespace(
        _perform_shutdown=broken, _QUIT_HARD_DEADLINE_SECONDS=150.0, _ipc_released=False,
        _teardown_complete_event=threading.Event(), _TEARDOWN_OWNED_ELSEWHERE_WAIT_SECONDS=0.01,
        _terminate_process=lambda: ended.append(1), _shutdown_audit=None,
    )
    chrome.WindowChromeMixin._ipc_quit(window)
    # "released" would be a lie: nobody finished the teardown
    assert ended == [1] and window._ipc_released is False and len(armed) == 1


def test_the_ipc_quit_reports_released_once_the_other_teardown_is_over(monkeypatch):
    import threading
    import main_window.window_chrome as chrome
    import main_window.window_lifecycle as lifecycle
    monkeypatch.setattr(lifecycle, "_arm_hard_exit", lambda *a, **k: None)
    monkeypatch.setattr(chrome.time, "sleep", lambda s: None)
    over = threading.Event()
    over.set()
    window = SimpleNamespace(
        _perform_shutdown=lambda: False, _QUIT_HARD_DEADLINE_SECONDS=150.0, _ipc_released=False,
        _teardown_complete_event=over, _TEARDOWN_OWNED_ELSEWHERE_WAIT_SECONDS=0.01,
        _terminate_process=lambda: None, _shutdown_audit=None)
    chrome.WindowChromeMixin._ipc_quit(window)
    assert window._ipc_released is True


def test_the_ipc_quit_waits_for_a_teardown_that_is_still_running(monkeypatch):
    """Ended before it, the process would die halfway through closing its session."""
    import threading
    import main_window.window_chrome as chrome
    import main_window.window_lifecycle as lifecycle
    monkeypatch.setattr(lifecycle, "_arm_hard_exit", lambda *a, **k: None)
    monkeypatch.setattr(chrome.time, "sleep", lambda s: None)
    over, over_at_the_end = threading.Event(), []
    other_path = threading.Timer(0.1, over.set)
    window = SimpleNamespace(
        _perform_shutdown=lambda: other_path.start() or False, _ipc_released=False,
        _QUIT_HARD_DEADLINE_SECONDS=150.0, _TEARDOWN_OWNED_ELSEWHERE_WAIT_SECONDS=30.0,
        _teardown_complete_event=over, _shutdown_audit=None,
        _terminate_process=lambda: over_at_the_end.append(over.is_set()))
    chrome.WindowChromeMixin._ipc_quit(window)
    other_path.join()
    assert over_at_the_end == [True] and window._ipc_released is True


def test_a_confirmed_exit_does_not_bring_the_window_back():
    import main_window.window_lifecycle as lifecycle
    shown = []
    window = SimpleNamespace(_exit_requested=True, Show=lambda *a: shown.append(1))
    assert lifecycle.WindowLifecycleMixin.restore_window(window) is None
    assert shown == []


def test_the_drafts_are_saved_before_the_slow_node_stop(monkeypatch):
    import main_window.window_lifecycle as lifecycle
    window, order = _teardown_window()
    monkeypatch.setattr(lifecycle, "save_drafts_before_exit", lambda w: order.append("drafts"))
    monkeypatch.setattr(lifecycle, "run_teardown_step_on_ui_thread", lambda fn, timeout=None: fn())
    monkeypatch.setattr(lifecycle.wx, "CallAfter", lambda fn, *a: fn(*a))
    lifecycle.WindowLifecycleMixin._perform_shutdown(window)
    assert order.index("drafts") < order.index("wpp") and order.count("drafts") == 2


def run_teardown_order():
    """The real _perform_shutdown on the stub window: the steps in the order they ran."""
    import main_window.window_lifecycle as lifecycle
    window, order = _teardown_window()
    saved = (lifecycle.save_drafts_before_exit, lifecycle.run_teardown_step_on_ui_thread, lifecycle.wx.CallAfter)
    lifecycle.save_drafts_before_exit = lambda w: None
    lifecycle.run_teardown_step_on_ui_thread = lambda fn, timeout=None: fn()
    lifecycle.wx.CallAfter = lambda fn, *a: fn(*a)
    try:
        lifecycle.WindowLifecycleMixin._perform_shutdown(window)
    finally:
        lifecycle.save_drafts_before_exit, lifecycle.run_teardown_step_on_ui_thread, lifecycle.wx.CallAfter = saved
    return order


def test_the_ring_monitor_is_closed_off_the_ui_thread(monkeypatch):
    import threading
    window = _window()
    seen = {}
    done = threading.Event()

    def close_monitor():
        seen["thread"] = threading.get_ident()
        done.set()

    window._stop_incoming_call_audio_monitor = close_monitor
    _confirm_exit(window, monkeypatch)
    assert done.wait(2) and seen["thread"] != threading.get_ident()
