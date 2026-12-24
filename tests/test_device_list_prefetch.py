"""The microphones are listed in a thread while Settings opens
(core/device_list_prefetch.py), and the Audio page never waits for them
(ui/dialogs/input_device_choices.py)."""

import threading
import types

import pytest

from core.device_list_prefetch import DeviceListPrefetch
from ui.dialogs import input_device_choices
from ui.dialogs.input_device_choices import InputDeviceChoicesMixin
from ui.dialogs.settings_dialog import SettingsDialog


def _ran(enumerate):
    prefetch = DeviceListPrefetch(enumerate, start=False)
    prefetch._run()
    return prefetch


def test_the_list_is_there_once_read():
    prefetch = _ran(lambda: [(1, "Mic")])
    assert prefetch.take() == [(1, "Mic")] and not prefetch.running()


def test_a_failure_hands_over_nothing():
    def fail():
        raise OSError("no audio service")
    prefetch = _ran(fail)
    assert prefetch.take() is None and not prefetch.running()


def test_a_list_not_ready_is_not_waited_for():
    prefetch = DeviceListPrefetch(lambda: [], start=False)
    assert prefetch.take() is None and prefetch.running()


def test_who_waits_is_told_once_when_it_arrives():
    told = []
    prefetch = DeviceListPrefetch(lambda: [(1, "Mic")], start=False)
    prefetch.when_ready(told.append)
    assert told == []
    prefetch._run()
    assert told == [[(1, "Mic")]]


def test_who_comes_after_is_told_at_once():
    told = []
    _ran(lambda: [(1, "Mic")]).when_ready(told.append)
    assert told == [[(1, "Mic")]]


def test_the_thread_lists_them():
    arrived = threading.Event()
    prefetch = DeviceListPrefetch(lambda: iter([(2, "Headset")]))
    prefetch.when_ready(lambda found: arrived.set())
    assert arrived.wait(10) and prefetch.take() == [(2, "Headset")]


class _Combo:
    def __init__(self):
        self.items = []
        self.selection = 0
        self.writes = 0

    def Set(self, items):
        self.items = items
        self.writes += 1

    def GetItems(self):
        return self.items

    def GetSelection(self):
        return self.selection

    def SetSelection(self, index):
        self.selection = index


class _Dialog(InputDeviceChoicesMixin):
    """The Audio page's microphone drop-down, without its window."""
    _current_combo_device_name = SettingsDialog._current_combo_device_name
    _select_device_in_combo = SettingsDialog._select_device_in_combo

    def __init__(self, ahead=None):
        self.main_window = types.SimpleNamespace(i18n=types.SimpleNamespace(t=lambda key: "Default"))
        self._audio_input_combo = _Combo()
        if ahead is not None:
            self._input_devices_ahead = ahead

    @property
    def chosen(self):
        return self._audio_input_combo.items[self._audio_input_combo.selection]


@pytest.fixture
def listings(monkeypatch):
    """No thread: each listing the page asks for waits here for its _run()."""
    made = []

    class Listing(DeviceListPrefetch):
        def __init__(self, enumerate):
            super().__init__(enumerate, start=False)
            made.append(self)

    monkeypatch.setattr(input_device_choices, "DeviceListPrefetch", Listing)
    monkeypatch.setattr(input_device_choices.wx, "CallAfter", lambda function, *args: function(*args))
    return made


def test_a_list_known_already_is_shown_at_once(listings):
    dialog = _Dialog(_ran(lambda: [(3, "USB mic")]))
    dialog._reload_input_devices("USB mic")
    assert dialog._audio_input_combo.items == ["Default", "USB mic"] and dialog.chosen == "USB mic"
    assert listings == []


def test_the_page_does_not_wait_and_shows_the_saved_microphone(listings):
    ahead = DeviceListPrefetch(lambda: [(1, "Array"), (3, "USB mic")], start=False)
    dialog = _Dialog(ahead)
    dialog._reload_input_devices("USB mic")
    assert dialog._audio_input_combo.items == ["Default", "USB mic"] and dialog.chosen == "USB mic"
    ahead._run()
    assert dialog._audio_input_combo.items == ["Default", "Array", "USB mic"]
    assert dialog.chosen == "USB mic"


def test_what_the_user_chose_meanwhile_is_kept(listings):
    ahead = DeviceListPrefetch(lambda: [(1, "Array")], start=False)
    dialog = _Dialog(ahead)
    dialog._reload_input_devices("USB mic")
    dialog._audio_input_combo.SetSelection(0)
    ahead._run()
    assert dialog.chosen == "Default"


def test_a_microphone_unplugged_stays_in_the_list(listings):
    dialog = _Dialog(_ran(lambda: [(1, "Array")]))
    dialog._reload_input_devices("USB mic")
    assert dialog.chosen == "USB mic"


def test_a_list_that_failed_changes_nothing(listings):
    def fail():
        raise OSError("no audio service")
    ahead = DeviceListPrefetch(fail, start=False)
    dialog = _Dialog(ahead)
    dialog._reload_input_devices("USB mic")
    ahead._run()
    assert dialog.chosen == "USB mic"


def test_an_old_list_is_asked_for_again_and_shown_meanwhile(listings, monkeypatch):
    dialog = _Dialog(_ran(lambda: [(1, "Array")]))
    dialog._reload_input_devices("Array")
    dialog._ask_for_input_devices()
    assert listings == [], "still fresh"
    monkeypatch.setattr(input_device_choices, "INPUT_DEVICES_FRESH_SECONDS", -1)
    monkeypatch.setattr(input_device_choices, "enumerate_input_devices",
                        lambda: [(1, "Array"), (2, "Just plugged in")])
    dialog._ask_for_input_devices()
    dialog._ask_for_input_devices()
    (listing,) = listings       # one at a time
    assert dialog._audio_input_combo.items == ["Default", "Array"]
    listing._run()
    assert dialog._audio_input_combo.items == ["Default", "Array", "Just plugged in"]


def test_the_same_list_again_does_not_touch_the_control(listings):
    dialog = _Dialog(_ran(lambda: [(1, "Array")]))
    dialog._reload_input_devices("Array")
    dialog._reload_input_devices()
    assert dialog._audio_input_combo.writes == 1


def test_a_list_for_a_window_closed_meanwhile_is_dropped(listings, monkeypatch):
    ahead = DeviceListPrefetch(lambda: [(1, "Array")], start=False)
    dialog = _Dialog(ahead)
    dialog._reload_input_devices("USB mic")
    monkeypatch.setattr(_Dialog, "__bool__", lambda self: False, raising=False)
    ahead._run()
    assert dialog._audio_input_combo.writes == 1
