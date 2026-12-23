"""Issue #1203, phase 2: Settings > Calls > "Call audio and video settings"
stages its choice in a draft that Settings' OK or Apply saves."""

from ui.dialogs.settings_dialog import SettingsDialog


class _Window:
    def __init__(self, stored):
        self.stored = stored
        self.calls = []

    def open_call_audio_settings(self, event, **kwargs):
        self.calls.append(kwargs)
        return self.stored


class _Stub:
    _on_call_audio_settings = SettingsDialog._on_call_audio_settings

    def __init__(self, stored):
        self.main_window = _Window(stored)
        self._call_devices_draft = {}
        self.dirty = 0

    def _mark_dirty(self, event=None):
        self.dirty += 1


def test_the_window_gets_the_dialogs_draft_and_both_sections():
    stub = _Stub(stored=True)
    stub._on_call_audio_settings(None)
    call = stub.main_window.calls[0]
    assert call["draft"] is stub._call_devices_draft
    assert call["include_audio"] and call["include_camera"]
    assert call["parent"] is stub


def test_a_stored_choice_marks_the_settings_changed_and_nothing_does_not():
    stub = _Stub(stored=True)
    stub._on_call_audio_settings(None)
    assert stub.dirty == 1
    stub = _Stub(stored=False)
    stub._on_call_audio_settings(None)
    assert stub.dirty == 0


def test_without_the_opener_nothing_happens():
    stub = _Stub(stored=True)
    stub.main_window = object()
    stub._on_call_audio_settings(None)
    assert stub.dirty == 0
