"""The microphones are listed in a thread while Settings opens
(core/device_list_prefetch.py), so building the Audio page does not start
PortAudio on the UI thread."""

import types

from core.device_list_prefetch import DeviceListPrefetch
from ui.dialogs import settings_dialog
from ui.dialogs.settings_dialog import SettingsDialog


def _ran(enumerate):
    prefetch = DeviceListPrefetch(enumerate, start=False)
    prefetch._run()
    return prefetch


def test_the_list_is_handed_over_once():
    prefetch = _ran(lambda: [(1, "Mic")])
    assert prefetch.take() == [(1, "Mic")]
    assert prefetch.take() is None


def test_a_failure_hands_over_nothing():
    def fail():
        raise OSError("no audio service")
    assert _ran(fail).take() is None


def test_a_list_not_ready_in_time_is_not_waited_for():
    assert DeviceListPrefetch(lambda: [], start=False).take(wait=0) is None


def test_the_thread_lists_them():
    assert DeviceListPrefetch(lambda: iter([(2, "Headset")])).take() == [(2, "Headset")]


class _Combo:
    def __init__(self):
        self.items = []

    def Set(self, items):
        self.items = items

    def GetSelection(self):
        return 0

    def SetSelection(self, index):
        pass


def _audio_stub(prefetch):
    stub = types.SimpleNamespace(
        main_window=types.SimpleNamespace(i18n=types.SimpleNamespace(t=lambda key: key)),
        _audio_output_combo=_Combo(), _audio_effects_combo=_Combo(),
        _audio_input_combo=_Combo())
    if prefetch is not None:
        stub._input_devices_ahead = prefetch
    stub._current_combo_device_name = lambda combo, names: None
    stub._select_device_in_combo = lambda combo, names, name: None
    return stub


def test_the_audio_page_uses_the_list_asked_ahead(monkeypatch):
    monkeypatch.setattr(settings_dialog, "enumerate_output_devices", lambda: [])
    monkeypatch.setattr(settings_dialog, "enumerate_input_devices",
                        lambda: (_ for _ in ()).throw(AssertionError("listed again")))
    stub = _audio_stub(_ran(lambda: [(3, "USB mic")]))
    SettingsDialog._reload_audio_device_choices(stub)
    assert stub._audio_input_device_names == ["USB mic"]
    assert "_input_devices_ahead" not in vars(stub)


def test_a_later_reload_lists_them_fresh(monkeypatch):
    monkeypatch.setattr(settings_dialog, "enumerate_output_devices", lambda: [])
    monkeypatch.setattr(settings_dialog, "enumerate_input_devices", lambda: [(4, "New mic")])
    stub = _audio_stub(None)
    SettingsDialog._reload_audio_device_choices(stub)
    assert stub._audio_input_device_names == ["New mic"]
