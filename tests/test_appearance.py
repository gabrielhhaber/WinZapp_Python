"""Appearance (issue #1063): the mode rules, the dark walk over native controls
(stub windows, no wx object is created) and the default.

Light is the default and means "never touched": the walk must not change a
control that was never painted dark."""
import sys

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


def test_going_back_to_light_gives_a_list_real_colours():
    """wx hands the null colour to a list as black: its rows were black on
    black after dark mode was turned off."""
    lst, field = Window(), TextCtrl()
    native = Native()
    native.light_colours = lambda window: ("white", "black") if window is lst else None
    root = Panel([lst, field])
    appearance.apply_appearance(root, True, colour, NULL, native)
    appearance.apply_appearance(root, False, colour, NULL, native)
    assert (lst.bg, lst.fg) == ("white", "black")
    assert (field.bg, field.fg) == (NULL, NULL) and root.bg == NULL


@pytest.mark.skipif(sys.platform != "win32", reason="Windows colours")
def test_only_lists_and_trees_need_windows_colours_by_name(wx_app):
    import wx
    from core.appearance_windows import WindowsNative
    native = WindowsNative()
    pair = (wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOW),
            wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOWTEXT))
    for name in ("ListCtrl", "TreeCtrl"):
        assert native.light_colours(type("Mine", (type(name, (), {}),), {})()) == pair
    assert native.light_colours(type("Panel", (), {})()) is None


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
    assert box.fg == radio.fg == NULL
    assert field.fg == appearance.TEXT
    assert (box, True) in native.controls and (radio, True) in native.controls
    appearance.apply_appearance(root, False, colour, NULL, native)
    assert box.bg == NULL and box.fg == NULL


# ── WhatsApp-style layout ────────────────────────────────────────────────────

@pytest.mark.parametrize("settings,expected", [
    ({"user_interface": {"visual_layout": True}}, True),
    ({"user_interface": {"visual_layout": False}}, False),
    ({"user_interface": {"visual_layout": "yes"}}, False),
    ({"user_interface": "oops"}, False),
    ({}, False),
    (None, False),
])
def test_wants_visual_layout(settings, expected):
    assert appearance.wants_visual_layout(settings) is expected


def test_the_visual_layout_is_off_in_the_shipped_settings():
    assert DEFAULT_SETTINGS["user_interface"]["visual_layout"] is False


@pytest.mark.parametrize("dark,high_contrast,expected", [
    (True, False, "dark"), (False, False, "light"),
    (True, True, "system"), (False, True, "system"),
])
def test_visual_theme(dark, high_contrast, expected):
    assert appearance.visual_theme(dark, high_contrast) == expected


class _MainWindow:
    """What AppearanceMixin reads of the main window; no wx object."""

    def __init__(self, visual, mode="dark"):
        self.settings = {"user_interface": {"visual_layout": visual, "appearance": mode}}


@pytest.fixture
def layout_calls(monkeypatch):
    from core import appearance_windows
    from main_window import appearance as mixin
    from ui import theme, whatsapp_layout
    calls = []
    monkeypatch.setattr(mixin.sys, "platform", "win32")
    monkeypatch.setattr(mixin.wx, "GetTopLevelWindows", lambda: [])
    monkeypatch.setattr(appearance_windows, "high_contrast_on", lambda: False)
    monkeypatch.setattr(appearance_windows, "system_is_dark", lambda: False)
    monkeypatch.setattr(theme, "current_theme", lambda: "system")
    monkeypatch.setattr(theme, "set_theme", lambda value: calls.append(value))
    monkeypatch.setattr(whatsapp_layout, "apply_for_current_theme",
                        lambda window: calls.append("layout"))
    window_class = type("Window", (_MainWindow, mixin.AppearanceMixin), {})
    return calls, window_class


def test_the_layout_is_not_touched_when_it_is_off(layout_calls):
    calls, window_class = layout_calls
    window = window_class(False, "light")
    window.install_visual_layout()
    window.apply_appearance()
    assert calls == [] and not getattr(window, "_visual_layout_active", False)


def test_the_layout_waits_until_the_window_is_built(layout_calls):
    calls, window_class = layout_calls
    window = window_class(True)
    window.apply_appearance()
    assert calls == []
    window.install_visual_layout()
    assert calls == ["dark", "layout"]


def test_the_layout_follows_the_mode_and_stays_until_a_restart(layout_calls):
    calls, window_class = layout_calls
    window = window_class(True)
    window.install_visual_layout()
    window.settings["user_interface"].update(visual_layout=False, appearance="light")
    window.apply_appearance()
    assert calls == ["dark", "layout", "light", "layout"]


def test_one_high_contrast_theme_after_another_recolours_the_lists(layout_calls, monkeypatch):
    from core import appearance_windows
    calls, window_class = layout_calls
    monkeypatch.setattr(appearance_windows, "high_contrast_on", lambda: True)
    window = window_class(True)
    window.install_visual_layout()
    window.apply_appearance()       # Windows said its colours changed
    assert calls == ["system", "layout", "system", "layout"]


# ── When the layout cannot be drawn, and when it is turned off ───────────────

@pytest.fixture
def broken_layout(layout_calls, monkeypatch):
    from main_window import appearance as mixin
    from ui import theme, whatsapp_layout
    current = ["system"]
    monkeypatch.setattr(theme, "current_theme", lambda: current[0])
    monkeypatch.setattr(theme, "set_theme", lambda value: current.__setitem__(0, value))
    monkeypatch.setattr(mixin.wx, "GetTopLevelWindows", lambda: ["gone", "main"])

    def fail(_window):
        raise RuntimeError("no room")
    monkeypatch.setattr(whatsapp_layout, "apply_for_current_theme", fail)
    painted = []

    def paint(_self, window, dark):
        if window == "gone":
            raise RuntimeError("deleted")
        painted.append(dark)
    window_class = type("Window", (_MainWindow, mixin.AppearanceMixin), {"_paint_window": paint})
    return window_class, painted, current


def test_a_layout_that_fails_leaves_the_plain_dark_window(broken_layout):
    window_class, painted, current = broken_layout
    window = window_class(True, "dark")
    window.apply_appearance()
    window.install_visual_layout()
    assert window._visual_layout_active is False
    assert current == ["system"] and painted == [True]


def test_a_layout_that_failed_is_not_tried_again(broken_layout):
    window_class, painted, current = broken_layout
    window = window_class(True, "light")
    window.install_visual_layout()
    window.settings["user_interface"]["appearance"] = "dark"
    window.apply_appearance()
    assert painted == [True] and current == ["system"]


def test_dark_mode_hands_the_windows_over_to_the_layout(layout_calls, monkeypatch):
    calls, window_class = layout_calls
    window = window_class(True, "dark")
    window._appearance_active = True
    window._paint_all_windows = lambda dark: calls.append(("paint", dark))
    window.install_visual_layout()
    assert calls == [("paint", False), "dark", "layout"]
    assert window._appearance_active is False


def test_a_new_font_size_or_language_only_redraws_a_layout_that_is_on(layout_calls):
    calls, window_class = layout_calls
    window = window_class(False)
    window.refresh_visual_layout()
    assert calls == []
    window = window_class(True)
    window.install_visual_layout()
    del calls[:]
    window.refresh_visual_layout()
    assert calls[-1] == "layout"


@pytest.mark.parametrize("active,ticked,restart", [
    (True, False, True), (True, True, False), (False, False, False), (False, True, False),
])
def test_turning_the_layout_off_asks_for_a_restart(layout_calls, active, ticked, restart):
    from types import SimpleNamespace
    from ui.dialogs.appearance_options import AppearanceOptionsMixin
    _calls, window_class = layout_calls
    window = window_class(active)
    window._visual_layout_active = active
    window.apply_appearance = lambda: None
    options = SimpleNamespace(
        main_window=window, _restart_required=False,
        _appearance_choice=SimpleNamespace(GetSelection=lambda: 0),
        _visual_layout_cb=SimpleNamespace(GetValue=lambda: ticked))
    AppearanceOptionsMixin._save_appearance_options(options)
    assert window.settings["user_interface"]["visual_layout"] is ticked
    assert options._restart_required is restart


def test_a_layout_that_fails_on_a_font_change_leaves_the_plain_dark_window(broken_layout, monkeypatch):
    window_class = broken_layout[0]
    window = window_class(True)
    window._visual_layout_ready = window._visual_layout_active = True
    plain = []
    monkeypatch.setattr(window_class, "apply_appearance", lambda self: plain.append(1), raising=False)
    window.refresh_visual_layout()
    assert plain == [1] and window._visual_layout_failed


def test_the_restart_is_asked_for_once():
    from types import SimpleNamespace
    from ui.dialogs.appearance_options import AppearanceOptionsMixin
    window = _MainWindow(True)
    window.visual_layout_off_needs_restart = lambda: not window.settings["user_interface"]["visual_layout"]
    page = SimpleNamespace(main_window=window, _restart_required=False,
                           _appearance_choice=SimpleNamespace(GetSelection=lambda: 0),
                           _visual_layout_cb=SimpleNamespace(GetValue=lambda: False))
    AppearanceOptionsMixin._save_appearance_options(page)
    assert page._restart_required
    page._restart_required = False
    AppearanceOptionsMixin._save_appearance_options(page)       # OK again, before restarting
    assert not page._restart_required


class _Button(Window):
    """Wrapped anew on every GetChildren(): the colour lives on the box."""

    def __init__(self, box, number):
        super().__init__()
        self.box, self.number = box, number

    def SetBackgroundColour(self, value):
        self.box.painted[self.number] = value


class RadioBox(Panel):
    """Named like the wx class. wxWidgets 3.4 gives it child buttons and wraps
    them anew on every GetChildren(), so a mark set on one is gone next time."""

    def __init__(self):
        super().__init__()
        self.painted = [None, None]

    def GetChildren(self):
        return [_Button(self, number) for number in range(2)]


def test_a_radio_box_button_with_a_fresh_wrapper_is_restored_in_light():
    box = RadioBox()
    appearance.apply_appearance(box, True, colour, NULL)
    assert box.painted == [colour(*appearance.WINDOW_BACKGROUND)] * 2
    appearance.apply_appearance(box, False, colour, NULL)
    assert box.painted == [NULL, NULL]


# ── The radio buttons of a wx.RadioBox (wxWidgets 3.4) ───────────────────────

class SharingRadioBox(Window):
    """Like the one of wxWidgets 3.4: it hands its text colour on to its buttons."""

    def __init__(self, count=3):
        super().__init__()
        self.children = [RadioButton() for _ in range(count)]

    def SetForegroundColour(self, value):
        super().SetForegroundColour(value)
        for button in self.children:
            button.SetForegroundColour(value)


SharingRadioBox.__name__ = "RadioBox"      # the walk goes by the class name


def test_the_text_colour_of_a_radio_box_never_stays_on_its_buttons():
    """A button left with one is owner-drawn: a plain button to a screen reader."""
    box = SharingRadioBox()
    root = Panel([box])
    appearance.apply_appearance(root, True, colour, NULL)
    assert box.fg == appearance.TEXT
    assert [b.fg for b in box.children] == [NULL] * 3
    appearance.apply_appearance(root, False, colour, NULL)
    assert box.fg == NULL and [b.fg for b in box.children] == [NULL] * 3


def test_a_light_text_colour_does_not_stay_on_the_buttons_either():
    box = SharingRadioBox()
    native = Native()
    native.light_colours = lambda window: ("white", "black")
    root = Panel([box])
    appearance.apply_appearance(root, True, colour, NULL, native)
    appearance.apply_appearance(root, False, colour, NULL, native)
    assert box.fg == "black" and [b.fg for b in box.children] == [NULL] * 3


def test_a_check_box_made_in_a_dark_window_loses_the_colour_it_inherited():
    """wx gives a new control its parent's colours: on a check box or radio
    button that is what makes it owner-drawn."""
    box, radio = CheckBox(), RadioButton()
    box.fg = radio.fg = appearance.TEXT
    appearance.apply_appearance(Panel([box, radio]), True, colour, NULL)
    assert box.fg == radio.fg == NULL


# ── Controls made in a window that is already on screen ──────────────────────

@pytest.mark.parametrize("dark,layout,expected", [
    (True, False, [("page", True)]), (False, False, []), (True, True, [])])
def test_new_controls_are_painted_only_in_plain_dark_mode(monkeypatch, dark, layout, expected):
    from main_window import appearance as mixin
    painted = []
    window = type("Window", (mixin.AppearanceMixin,), {
        "_appearance_is_dark": lambda self: dark,
        "_paint_window": lambda self, page, value: painted.append((page, value))})()
    window._visual_layout_active = layout
    window.paint_built_controls("page")
    assert painted == expected


def test_new_controls_that_cannot_be_painted_do_not_stop_the_page():
    from main_window import appearance as mixin

    def fail(self, page, value):
        raise RuntimeError("deleted")
    window = type("Window", (mixin.AppearanceMixin,), {
        "_appearance_is_dark": lambda self: True, "_paint_window": fail})()
    window.paint_built_controls("page")
