"""Camera selection for video calls, following the pattern already shipped for
call audio devices (settings["call_audio_devices"], open_call_audio_settings()).

Camera enumeration is extracted out of CameraCapture.start()'s device-listing
subprocess call into core.call_video.list_camera_devices() so the new settings
dialog can reuse it without a second copy of the same subprocess invocation
(covered directly in tests/test_call_video.py). This file covers the settings
side: open_call_audio_settings()'s include_audio/include_camera flags picking
which rows the dialog shows, and apply() writing only the settings section(s)
that were actually shown.

open_call_audio_settings() ends in dialog.ShowModal(), which blocks on a real
modal event loop — so, same approach as other dialog-opening methods tested
in this repo (e.g. the connection_dial.ShowModal() tests in
test_unattended_qr_halt.py / test_another_number_linked_wipe.py), ShowModal()
itself is monkeypatched: the fake finds the Apply button among the dialog's
real children and fires its bound handler directly, then returns without
ever pumping a real modal loop. MainWindow is a wx.Frame and cannot be
instantiated without a running wx.App, so open_call_audio_settings() is
exercised as a plain function bound onto a stub, the same approach as
tests/test_incoming_call_answer_without_video.py — but building the real
wx.Dialog it constructs still needs a real wx.App, hence the `wxgui` marker
and `hidden_frame()` for the parent.
"""

import pytest
import wx

from main import MainWindow
from tests.conftest import hidden_frame
from tests.god_modules import patch_main_global


class _I18n:
    def t(self, key):
        return {
            "voice_call_settings_title": "Call settings",
            "voice_call_video_settings_title": "Call video settings",
            "voice_call_recording_devices": "Recording devices",
            "voice_call_playback_devices": "Playback devices",
            "voice_call_camera_devices": "Camera",
            "audio_device_default": "System default",
            "cancel": "Cancel",
            "apply": "Apply",
            "ok": "OK",
        }.get(key, key)


class _CallSettingsMainWindow:
    open_call_audio_settings = MainWindow.open_call_audio_settings
    call_audio_device = MainWindow.call_audio_device
    _session_call_audio_device = MainWindow._session_call_audio_device
    _call_device_shown = MainWindow._call_device_shown
    _reopen_call_camera_if_running = MainWindow._reopen_call_camera_if_running
    commit_call_device_draft = MainWindow.commit_call_device_draft

    def __init__(self):
        self.settings = {}
        self.i18n = _I18n()
        self._call_audio_session = None
        self._call_camera_capture = None
        self.save_calls = 0
        self.audio_restarts = 0
        self.camera_stops = 0
        self.camera_starts = 0

    def _find_api_ffmpeg(self):
        return "ffmpeg.exe"

    def end_session_audio_devices(self, **kwargs):
        self.ended_sessions = getattr(self, "ended_sessions", []) + [kwargs]

    def save_settings(self):
        self.save_calls += 1

    def _restart_active_voice_call_audio(self, **_kwargs):
        self.audio_restarts += 1

    def _stop_call_camera(self):
        self.camera_stops += 1
        self._call_camera_capture = None

    def _start_call_camera(self):
        self.camera_starts += 1

    def _resume_call_camera(self):
        # apply() reopens the camera through the same guarded path as the
        # video-on button (see _call_camera_resuming).
        self._start_call_camera()
        self._call_camera_resuming = False


def _click_apply_and_close(dialog):
    """Fire the dialog's own Apply handler without pumping a real modal loop."""
    apply_button = next(
        child for child in dialog.GetChildren()
        if isinstance(child, wx.Button) and child.GetId() == wx.ID_APPLY
    )
    apply_button.GetEventHandler().ProcessEvent(
        wx.CommandEvent(wx.wxEVT_COMMAND_BUTTON_CLICKED, apply_button.GetId())
    )
    return wx.ID_OK


@pytest.fixture(autouse=True)
def _stub_device_enumeration(monkeypatch):
    patch_main_global(monkeypatch, "enumerate_input_devices", lambda: [(0, "Mic A")])
    monkeypatch.setattr(
        "sounddevice.query_devices",
        lambda: [{"name": "Speaker A", "max_output_channels": 2}],
    )
    monkeypatch.setattr(
        "core.call_video.list_camera_devices", lambda ffmpeg: ["Cam A", "Cam B"]
    )
    monkeypatch.setattr(
        "main.threading.Thread",
        lambda target=None, args=(), kwargs=None, daemon=None, name=None: _InlineThread(target),
    )
    # The camera scan reports back with wx.CallAfter: here it lands at once.
    monkeypatch.setattr("wx.CallAfter", lambda function, *args: function(*args))


class _InlineThread:
    def __init__(self, target, name=None):
        self._target = target

    def start(self):
        self._target()


@pytest.mark.wxgui
def test_audio_only_dialog_shows_no_camera_row_and_keeps_default_title(wx_app):
    frame = hidden_frame()
    stub = _CallSettingsMainWindow()
    captured = {}

    def fake_show_modal(self):
        captured["title"] = self.GetTitle()
        captured["combos"] = [c for c in self.GetChildren() if isinstance(c, wx.ComboBox)]
        return _click_apply_and_close(self)

    orig_show_modal = wx.Dialog.ShowModal
    wx.Dialog.ShowModal = fake_show_modal
    try:
        stub.open_call_audio_settings(parent=frame)
    finally:
        wx.Dialog.ShowModal = orig_show_modal
        frame.Destroy()

    assert captured["title"] == "Call settings"
    assert len(captured["combos"]) == 2  # mic + speaker, no camera
    assert "call_video_devices" not in stub.settings
    assert stub.camera_starts == 0
    assert stub.camera_stops == 0


@pytest.mark.wxgui
def test_camera_only_dialog_shows_one_combo_and_the_video_title(wx_app):
    frame = hidden_frame()
    stub = _CallSettingsMainWindow()
    captured = {}

    def fake_show_modal(self):
        captured["title"] = self.GetTitle()
        combos = [c for c in self.GetChildren() if isinstance(c, wx.ComboBox)]
        captured["combos"] = combos
        combos[0].SetStringSelection("Cam B")
        return _click_apply_and_close(self)

    orig_show_modal = wx.Dialog.ShowModal
    wx.Dialog.ShowModal = fake_show_modal
    try:
        stub.open_call_audio_settings(parent=frame, include_audio=False, include_camera=True)
    finally:
        wx.Dialog.ShowModal = orig_show_modal
        frame.Destroy()

    assert captured["title"] == "Call video settings"
    assert len(captured["combos"]) == 1
    # Only the camera section was written; the audio section is untouched.
    assert "call_audio_devices" not in stub.settings
    assert stub.settings["call_video_devices"]["camera_name"] == "Cam B"
    assert stub.save_calls == 1
    assert stub.audio_restarts == 0


@pytest.mark.wxgui
def test_camera_apply_restarts_a_running_capture_live(wx_app):
    frame = hidden_frame()
    stub = _CallSettingsMainWindow()
    stub._call_camera_capture = object()  # a call's camera is already running

    def fake_show_modal(self):
        combo = next(c for c in self.GetChildren() if isinstance(c, wx.ComboBox))
        combo.SetStringSelection("Cam B")
        return _click_apply_and_close(self)

    orig_show_modal = wx.Dialog.ShowModal
    wx.Dialog.ShowModal = fake_show_modal
    try:
        stub.open_call_audio_settings(parent=frame, include_audio=False, include_camera=True)
    finally:
        wx.Dialog.ShowModal = orig_show_modal
        frame.Destroy()

    assert stub.camera_stops == 1
    assert stub.camera_starts == 1


@pytest.mark.wxgui
def test_apply_without_a_new_camera_leaves_a_running_capture_alone(wx_app):
    frame = hidden_frame()
    stub = _CallSettingsMainWindow()
    stub._call_camera_capture = object()

    orig_show_modal = wx.Dialog.ShowModal
    wx.Dialog.ShowModal = lambda self: _click_apply_and_close(self)
    try:
        stub.open_call_audio_settings(parent=frame, include_audio=True, include_camera=True)
    finally:
        wx.Dialog.ShowModal = orig_show_modal
        frame.Destroy()

    assert stub.camera_stops == 0
    assert stub.camera_starts == 0


@pytest.mark.wxgui
def test_audio_only_apply_never_touches_a_running_camera(wx_app):
    frame = hidden_frame()
    stub = _CallSettingsMainWindow()
    stub._call_camera_capture = object()

    def fake_show_modal(self):
        return _click_apply_and_close(self)

    orig_show_modal = wx.Dialog.ShowModal
    wx.Dialog.ShowModal = fake_show_modal
    try:
        stub.open_call_audio_settings(parent=frame)
    finally:
        wx.Dialog.ShowModal = orig_show_modal
        frame.Destroy()

    assert stub.camera_stops == 0
    assert stub.camera_starts == 0


@pytest.mark.wxgui
def test_the_camera_box_is_filled_when_the_scan_ends_not_before(wx_app, monkeypatch):
    frame = hidden_frame()
    stub = _CallSettingsMainWindow()
    pending = []
    monkeypatch.setattr("wx.CallAfter", lambda function, *args: pending.append((function, args)))
    seen = {}

    def fake_show_modal(self):
        combo = [c for c in self.GetChildren() if isinstance(c, wx.ComboBox)][0]
        seen["before"] = combo.GetCount()
        for function, args in pending:
            function(*args)
        seen["after"] = [combo.GetString(i) for i in range(combo.GetCount())]
        return _click_apply_and_close(self)

    orig_show_modal = wx.Dialog.ShowModal
    wx.Dialog.ShowModal = fake_show_modal
    try:
        stub.open_call_audio_settings(parent=frame, include_audio=False, include_camera=True)
    finally:
        wx.Dialog.ShowModal = orig_show_modal
        frame.Destroy()

    assert seen["before"] == 1  # only "Default" while the scan runs
    assert seen["after"][1:] == ["Cam A", "Cam B"]


@pytest.mark.wxgui
def test_a_scan_that_ends_after_the_dialog_closed_changes_nothing(wx_app, monkeypatch):
    frame = hidden_frame()
    stub = _CallSettingsMainWindow()
    pending = []
    monkeypatch.setattr("wx.CallAfter", lambda function, *args: pending.append((function, args)))

    orig_show_modal = wx.Dialog.ShowModal
    wx.Dialog.ShowModal = lambda self: _click_apply_and_close(self)
    try:
        stub.open_call_audio_settings(parent=frame, include_audio=False, include_camera=True)
    finally:
        wx.Dialog.ShowModal = orig_show_modal
        frame.Destroy()

    for function, args in pending:
        function(*args)  # must not touch the destroyed box


def _open_in_draft_mode(stub, frame, draft, *, change):
    def fake_show_modal(self):
        combos = [c for c in self.GetChildren() if isinstance(c, wx.ComboBox)]
        change(combos)
        return _click_apply_and_close(self)

    orig_show_modal = wx.Dialog.ShowModal
    wx.Dialog.ShowModal = fake_show_modal
    try:
        return stub.open_call_audio_settings(
            parent=frame, include_audio=True, include_camera=True, draft=draft)
    finally:
        wx.Dialog.ShowModal = orig_show_modal
        frame.Destroy()


@pytest.mark.wxgui
def test_with_a_draft_nothing_is_saved_and_a_running_call_is_untouched(wx_app):
    frame = hidden_frame()
    stub = _CallSettingsMainWindow()
    stub._call_audio_session = object()
    stub._call_camera_capture = object()
    draft = {}
    stored = _open_in_draft_mode(
        stub, frame, draft, change=lambda combos: combos[-1].SetStringSelection("Cam B"))

    assert stored is True
    assert draft["video"]["camera_name"] == "Cam B"
    assert "call_audio_devices" not in stub.settings or not stub.settings["call_audio_devices"]
    assert "call_video_devices" not in stub.settings or not stub.settings["call_video_devices"]
    assert stub.save_calls == 0
    assert stub.audio_restarts == 0
    assert stub.camera_stops == 0
    assert getattr(stub, "ended_sessions", []) == []


@pytest.mark.wxgui
def test_with_a_draft_pressing_ok_without_a_change_stores_nothing(wx_app):
    frame = hidden_frame()
    stub = _CallSettingsMainWindow()
    stored = _open_in_draft_mode(stub, frame, {}, change=lambda combos: None)
    assert stored is False


def test_committing_a_draft_saves_it_and_a_running_call_follows():
    stub = _CallSettingsMainWindow()
    stub._call_audio_session = object()
    stub._call_camera_capture = object()
    stub.settings = {"call_video_devices": {"camera_name": "Cam A"}}
    stub.commit_call_device_draft({
        "audio": {"input_device_name": "Mic B", "echo_cancellation": False},
        "video": {"camera_name": "Cam B"},
    })
    assert stub.settings["call_audio_devices"]["input_device_name"] == "Mic B"
    assert stub.settings["call_audio_devices"]["echo_cancellation"] is False
    assert stub.settings["call_video_devices"]["camera_name"] == "Cam B"
    assert stub.ended_sessions == [{"call": True, "kinds": ("input",)}]
    assert stub.audio_restarts == 1
    assert stub.camera_stops == 1


def test_committing_an_unchanged_camera_leaves_a_running_capture_alone():
    stub = _CallSettingsMainWindow()
    stub._call_camera_capture = object()
    stub.settings = {"call_video_devices": {"camera_name": "Cam A"}}
    stub.commit_call_device_draft({"video": {"camera_name": "Cam A"}})
    assert stub.camera_stops == 0


def test_committing_an_empty_draft_changes_nothing():
    stub = _CallSettingsMainWindow()
    stub.commit_call_device_draft({"audio": {}, "video": {}})
    assert stub.settings == {}
    assert stub.audio_restarts == 0
