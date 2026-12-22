"""Switching call audio devices must not touch the call's camera.

_restart_active_voice_call_audio() used to stop the audio through the same
path as the end of a call, which stopped the camera and replaced
_active_voice_call with a fresh dict. _start_call_camera() compares that
object by identity to tell "same call" from "another call", so a camera being
reopened alongside the switch was always discarded: the other person saw black
for the rest of the call and nothing was spoken.

MainWindow cannot be instantiated without a wx.App, so the three methods are
bound onto a plain stub; the worker thread is run inline.
"""

import threading

import pytest

import main
from main import MainWindow


class _Audio:
    def __init__(self, fail=False):
        self.fail = fail
        self.started = 0
        self.stopped = 0
        self.bridge_notified = []
        self.microphone_muted = False
        self.muted_when_started = None

    def start(self):
        self.started += 1
        self.muted_when_started = self.microphone_muted
        if self.fail:
            raise OSError("device refused")

    def stop(self, *, notify_bridge=True):
        self.stopped += 1
        self.bridge_notified.append(notify_bridge)

    def set_microphone_muted(self, muted):
        self.microphone_muted = bool(muted)


class _Ws:
    instance_name = "session"

    def __init__(self):
        self.audio_stream_stops = 0

    def stop_call_audio_stream(self):
        self.audio_stream_stops += 1


class _I18n:
    def t(self, key):
        return key


class _CallWindow:
    _restart_active_voice_call_audio = MainWindow._restart_active_voice_call_audio
    _stop_voice_call_audio = MainWindow._stop_voice_call_audio
    _start_voice_call_audio = MainWindow._start_voice_call_audio

    def __init__(self, *, fail_new_devices=False):
        self._call_action_lock = threading.Lock()
        self._call_audio_session = _Audio()
        self._call_ring_audio_session = None
        self._call_audio_stop_timer = None
        self._call_audio_restart_pending = False
        self._incoming_call_details = {}
        self._voice_call_last_announced_state = "ACTIVE"
        self._active_voice_call = {
            "identity": "CALL1", "call_id": "CALL1", "peer_jid": "p@s.whatsapp.net",
            "name": "Ana", "outgoing": True, "is_video": True,
        }
        self._call_camera_capture = object()
        self.camera_stops = []
        self.spoken = []
        self.ws = _Ws()
        self.token = "session"
        self.i18n = _I18n()
        self._fail_new_devices = fail_new_devices

    def _build_call_audio_session(self):
        return _Audio(fail=self._fail_new_devices), "session"

    def _stop_incoming_call_audio_monitor(self):
        pass

    def _stop_call_camera(self, *, reset_availability=False, native=False):
        self.camera_stops.append(reset_availability)
        self._call_camera_capture = None

    def _sync_voice_call_bar(self):
        pass

    def output(self, text, interrupt=False):
        self.spoken.append(text)


class _InlineThread:
    def __init__(self, target=None, args=(), daemon=None, **_kw):
        self._target, self._args = target, args

    def start(self):
        self._target(*self._args)


@pytest.fixture(autouse=True)
def _inline(monkeypatch):
    monkeypatch.setattr(main.threading, "Thread", _InlineThread)
    monkeypatch.setattr(main.wx, "CallAfter", lambda fn, *a, **k: fn(*a, **k))
    monkeypatch.setattr(main.time, "sleep", lambda _s: None)


def test_switching_devices_keeps_the_camera_and_the_same_call_record():
    window = _CallWindow()
    call = window._active_voice_call
    capture = window._call_camera_capture
    old_audio = window._call_audio_session

    window._restart_active_voice_call_audio()

    assert old_audio.stopped == 1
    assert window._call_audio_session is not old_audio
    assert window._call_audio_session.started == 1
    # the object a concurrent _start_call_camera() captured is still the call
    assert window._active_voice_call is call
    assert window._call_camera_capture is capture
    assert window.camera_stops == []
    assert window._voice_call_last_announced_state == "ACTIVE"
    assert window.spoken == []


def test_a_switch_that_cannot_open_any_device_still_tears_the_call_down():
    window = _CallWindow(fail_new_devices=True)

    window._restart_active_voice_call_audio()

    assert window._call_audio_session is None
    assert window._active_voice_call is None
    assert window.camera_stops == [True]
    assert window.spoken == ["voice_call_device_switch_failed"]


def test_switching_devices_does_not_disable_the_page_bridge():
    """call:audio:stop makes the page bridge reset() and disable itself, and
    nothing in a switch enables it again: the new session kept sending the
    microphone, the page dropped every frame, and the other person stopped
    hearing the user for the rest of the call (voice and video alike)."""
    window = _CallWindow()
    old_audio = window._call_audio_session

    window._restart_active_voice_call_audio()

    assert old_audio.bridge_notified == [False]
    assert window.ws.audio_stream_stops == 0
    assert window._call_audio_session.started == 1


def test_a_switch_keeps_the_microphone_muted():
    window = _CallWindow()
    window._call_audio_session.set_microphone_muted(True)

    window._restart_active_voice_call_audio()

    new_audio = window._call_audio_session
    assert new_audio.microphone_muted is True
    # muted before the new microphone opened, not after its first frames
    assert new_audio.muted_when_started is True


def test_a_switch_keeps_an_unmuted_microphone_unmuted():
    window = _CallWindow()

    window._restart_active_voice_call_audio()

    assert window._call_audio_session.microphone_muted is False


def test_a_switch_that_cannot_open_any_device_resets_the_page_bridge():
    window = _CallWindow(fail_new_devices=True)

    window._restart_active_voice_call_audio()

    assert window.ws.audio_stream_stops == 1


def test_ending_a_call_still_resets_the_page_bridge():
    window = _CallWindow()
    audio = window._call_audio_session

    window._stop_voice_call_audio()

    assert audio.bridge_notified == [True]
    assert window.ws.audio_stream_stops == 1


def test_ending_a_call_still_stops_the_camera():
    window = _CallWindow()

    window._stop_voice_call_audio()

    assert window.camera_stops == [True]
    assert window._active_voice_call is None


def test_a_new_call_still_gets_its_own_record():
    window = _CallWindow()
    window._call_audio_session = None
    window._active_voice_call = None

    window._start_voice_call_audio("CALL2", {"call_id": "CALL2", "is_video": False})

    assert window._active_voice_call["call_id"] == "CALL2"
    assert window._voice_call_last_announced_state == ""


def test_a_call_that_ends_during_the_switch_is_not_reopened():
    """Review nit: ENDED arrives without _call_action_lock, so it can land
    between the switch's stop and its start. Reopening then would capture
    the microphone for a call that is already over."""
    window = _CallWindow()
    window._call_audio_session = None
    window._active_voice_call = None

    opened = window._start_voice_call_audio("CALL1", {"call_id": "CALL1"}, keep_active_call=True)

    assert opened is False
    assert window._call_audio_session is None
    assert window._active_voice_call is None


def test_multiparty_audio_keeps_person_chat_when_there_is_no_group_jid():
    window = _CallWindow()
    # This starts a fresh multiparty call, not a device switch of CALL1.
    window._active_voice_call = None
    window._call_audio_session = None
    window._start_voice_call_audio("MULTI", {
        "call_id": "MULTI", "is_group": True, "group_jid": "",
        "peer_jid": "555000001@lid", "name": "Contact",
    })
    assert window._active_voice_call["peer_jid"] == "555000001@lid"
    assert window._active_voice_call["group_jid"] == ""


def test_the_call_settings_camera_reopen_uses_the_guarded_path():
    import inspect
    source = inspect.getsource(MainWindow._reopen_call_camera_if_running)
    assert 'not getattr(self, "_call_camera_resuming", False)' in source
    assert "target=self._resume_call_camera" in source
    assert "target=self._start_call_camera" not in source
    # Both the live window and a committed Settings draft go through it.
    assert "self._reopen_call_camera_if_running()" in inspect.getsource(
        MainWindow.open_call_audio_settings)
    assert "self._reopen_call_camera_if_running()" in inspect.getsource(
        MainWindow.commit_call_device_draft)



def test_a_mute_toggled_while_the_switch_waits_is_carried_over(monkeypatch):
    """Review: the mute used to be read when the switch was asked for, so a
    toggle before the worker ran went to the old session and was lost."""
    pending = []

    class _Deferred:
        def __init__(self, target=None, args=(), daemon=None, **_kw):
            self._target, self._args = target, args

        def start(self):
            pending.append(self)

    monkeypatch.setattr(main.threading, "Thread", _Deferred)
    window = _CallWindow()
    old = window._call_audio_session

    window._restart_active_voice_call_audio()
    old.set_microphone_muted(True)  # toggled before the worker gets to run
    pending[0]._target(*pending[0]._args)

    assert window._call_audio_session.muted_when_started is True


def test_a_switch_shares_the_same_desktop_audio_again():
    """The old session's share stopped with it and the user heard nothing;
    the replacement session must share the same sources again."""
    from types import SimpleNamespace

    window = _CallWindow()
    call = window._active_voice_call
    old_audio = window._call_audio_session
    settings = (True, False, None, 150)
    old_audio.desktop_audio = SimpleNamespace(settings=settings)
    stops = []
    old_audio.stop_desktop_audio = lambda: stops.append(True) or True
    resumed = []
    window._resume_call_desktop_audio = lambda active, share: resumed.append((active, share))

    window._restart_active_voice_call_audio()

    assert stops
    assert resumed == [(call, settings)]
    assert window.spoken == []


def test_a_switch_without_a_share_resumes_nothing():
    window = _CallWindow()
    resumed = []
    window._resume_call_desktop_audio = lambda *args: resumed.append(args)

    window._restart_active_voice_call_audio()

    assert resumed == []


def test_a_change_of_the_windows_default_lists_the_devices_again_between_close_and_reopen(monkeypatch):
    """PortAudio reads the device list and the defaults only when it starts:
    the headset that became Windows' default is reached only after a refresh,
    and the refresh closes every PortAudio stream, so it must come after the
    old session closed and before the new one opens."""
    import core.call_audio
    import core.default_audio_endpoints as endpoints

    window = _CallWindow()
    old_audio = window._call_audio_session
    order = []
    monkeypatch.setattr(endpoints, "refresh_portaudio_devices",
                        lambda sd: order.append(("refresh", old_audio.stopped)))
    monkeypatch.setattr(core.call_audio, "sd", object())
    original_start = window._start_voice_call_audio

    def _start(*args, **kwargs):
        order.append(("start", old_audio.stopped))
        return original_start(*args, **kwargs)
    window._start_voice_call_audio = _start

    assert window._restart_active_voice_call_audio(refresh_device_list=True) is True

    assert order == [("refresh", 1), ("start", 1)]
    assert window._call_audio_session.started == 1


def test_a_device_chosen_in_the_settings_does_not_refresh_portaudio(monkeypatch):
    import core.default_audio_endpoints as endpoints

    calls = []
    monkeypatch.setattr(endpoints, "refresh_portaudio_devices", lambda sd: calls.append(sd))
    window = _CallWindow()

    window._restart_active_voice_call_audio()

    assert calls == []


def test_a_switch_already_running_is_reported_as_not_started():
    window = _CallWindow()
    window._call_audio_restart_pending = True

    assert window._restart_active_voice_call_audio(refresh_device_list=True) is False


def test_the_call_settings_show_the_device_the_call_is_on_and_save_only_a_moved_box():
    """A quick switch's override kept winning when the user re-picked the saved
    device in the call settings (the boxes showed the saved one, so it was "no
    change"): the call kept the old microphone."""
    import inspect
    source = inspect.getsource(MainWindow.open_call_audio_settings)
    assert 'input_names, self._call_device_shown("input", audio_cfg, draft)' in source
    assert 'output_names, self._call_device_shown("output", audio_cfg, draft)' in source
    # ...and with no draft that is still the device the call is on.
    assert "return self.call_audio_device(kind)" in inspect.getsource(
        MainWindow._call_device_shown)
    assert 'if input_combo.GetSelection() != shown_devices["input"]:' in source
    assert 'if output_combo.GetSelection() != shown_devices["output"]:' in source


def test_the_call_settings_read_the_device_list_again_when_the_call_reopens():
    """"Default" is PortAudio's default of the moment it listed the devices; a
    microphone made default in Windows afterwards was never reached."""
    import inspect
    source = inspect.getsource(MainWindow.open_call_audio_settings)
    assert "self._restart_active_voice_call_audio(refresh_device_list=True)" in source
