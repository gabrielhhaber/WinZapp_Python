"""Appearance (issue #1063): the mode rules, the dark walk over native controls
(stub windows, no wx object is created) and the default.

Light is the default and means "never touched": the walk must not change a
control that was never painted dark."""
import pytest

from core import appearance
from core.utils import DEFAULT_SETTINGS

NULL = "null"


def colour(r, g, b):
    return (r, g, b)


class Window:
    def __init__(self):
        self.bg = self.fg = None
        self.children = []
        self.calls = 0

    def GetChildren(self):
        return self.children

    def SetBackgroundColour(self, value):
        self.bg = value
        self.calls += 1

    def SetForegroundColour(self, value):
        self.fg = value

    def Refresh(self):
        pass


class TextCtrl(Window):
    """Named like the wx class: the walk tells fields apart by class name."""


class Panel(Window):
    def __init__(self, children=()):
        super().__init__()
        self.children = list(children)
        self.log = []

    def Freeze(self):
        self.log.append("freeze")

    def Thaw(self):
        self.log.append("thaw")


class Native:
    def __init__(self):
        self.controls = []
        self.top = []

    def control(self, window, dark):
        self.controls.append((window, dark))

    def top_level(self, window, dark):
        self.top.append((window, dark))


@pytest.mark.parametrize("value,expected", [
    ("dark", "dark"), ("system", "system"), ("light", "light"),
    ("DARK", "light"), ("", "light"), (None, "light"), (1, "light"), (True, "light"),
])
def test_normalize(value, expected):
    assert appearance.normalize(value) == expected


def test_mode_of_reads_the_settings_dict():
    assert appearance.mode_of({"user_interface": {"appearance": "dark"}}) == "dark"
    assert appearance.mode_of({"user_interface": "oops"}) == "light"
    assert appearance.mode_of({}) == "light"
    assert appearance.mode_of(None) == "light"


def test_default_is_light_in_the_shipped_settings():
    assert DEFAULT_SETTINGS["user_interface"]["appearance"] == appearance.DEFAULT == "light"


@pytest.mark.parametrize("mode,system_dark,high_contrast,expected", [
    ("light", True, False, False),
    ("dark", False, False, True),
    ("system", True, False, True),
    ("system", False, False, False),
    ("dark", True, True, False),       # high contrast always wins
    ("system", True, True, False),
    ("garbage", True, False, False),
])
def test_wants_dark(mode, system_dark, high_contrast, expected):
    assert appearance.wants_dark(mode, system_dark, high_contrast) is expected


def test_dark_paints_every_control_and_fields_get_the_field_colour():
    field, plain = TextCtrl(), Panel()
    root = Panel([plain, Panel([field])])
    native = Native()
    appearance.apply_appearance(root, True, colour, NULL, native)
    assert field.bg == appearance.FIELD_BACKGROUND
    assert plain.bg == appearance.WINDOW_BACKGROUND
    assert root.bg == appearance.WINDOW_BACKGROUND
    assert field.fg == appearance.TEXT
    assert root.log == ["freeze", "thaw"]
    assert len(native.controls) == 4 and all(dark for _, dark in native.controls)
    assert native.top == [(root, True)]


def test_light_after_dark_resets_only_what_was_painted():
    painted, untouched = TextCtrl(), TextCtrl()
    root = Panel([painted])
    appearance.apply_appearance(root, True, colour, NULL)
    appearance.apply_appearance(root, False, colour, NULL)
    assert painted.bg == NULL and painted.fg == NULL and root.bg == NULL
    appearance.apply_appearance(Panel([untouched]), False, colour, NULL)
    assert untouched.calls == 0


def test_light_when_never_dark_touches_nothing():
    child = TextCtrl()
    root = Panel([child])
    native = Native()
    appearance.apply_appearance(root, False, colour, NULL, native)
    assert child.calls == 0 and root.log == [] and native.controls == [] and native.top == []


def test_a_destroyed_control_does_not_stop_the_walk():
    class Gone(TextCtrl):
        def SetBackgroundColour(self, value):
            raise RuntimeError("wrapped C/C++ object has been deleted")

    after = TextCtrl()
    appearance.apply_appearance(Panel([Gone(), after]), True, colour, NULL)
    assert after.bg == appearance.FIELD_BACKGROUND


def test_non_windows_native_does_nothing(monkeypatch):
    from core import appearance_windows
    monkeypatch.setattr(appearance_windows, "_IS_WINDOWS", False)
    assert appearance_windows.system_is_dark() is False
    assert appearance_windows.high_contrast_on() is False
    native = appearance_windows.WindowsNative()
    native.control(object(), True)
    native.top_level(object(), True)


class CheckBox(Window):
    """Named like the wx class. A foreground colour on a wxMSW check box makes
    it owner-drawn, so a screen reader announces a button (issue #1178)."""


class RadioButton(CheckBox):
    pass


def test_check_boxes_and_radio_buttons_keep_their_own_text_colour():
    box, radio, field = CheckBox(), RadioButton(), TextCtrl()
    root = Panel([box, radio, field])
    native = Native()
    appearance.apply_appearance(root, True, colour, NULL, native)
    assert box.bg == radio.bg == appearance.WINDOW_BACKGROUND
    assert box.fg is None and radio.fg is None
    assert field.fg == appearance.TEXT
    assert (box, True) in native.controls and (radio, True) in native.controls
    appearance.apply_appearance(root, False, colour, NULL, native)
    assert box.bg == NULL and box.fg is None
