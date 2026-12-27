"""Colour theme (client/ui/theme.py, theme_colours.py): the colours and the
rules, and what happens to native controls inside a hidden frame."""

import sys
import types

import pytest

import ui.theme as theme
import ui.theme_colours as colours
from tests.conftest import hidden_frame


def test_normalize_theme_accepts_known_values():
    assert theme.normalize_theme("dark") == "dark"
    assert theme.normalize_theme(" Light ") == "light"
    assert theme.normalize_theme("system") == "system"


def test_normalize_theme_falls_back_to_system():
    for value in (None, "", "blue", 3, {"x": 1}):
        assert theme.normalize_theme(value) == "system"


def test_system_theme_has_no_palette():
    assert theme.palette_for("system") is None
    assert theme.palette_for(None) is None


def test_palettes_match_their_mode():
    assert theme.palette_for("dark").dark is True
    assert theme.palette_for("light").dark is False


def contrast(a, b):
    def luminance(hex_colour):
        channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_text_contrasts_with_every_background():
    # WCAG AAA (7:1) for body text: the theme is meant for low-vision users.
    for pal in (theme.LIGHT, theme.DARK):
        for background in (pal.window, pal.surface, pal.field):
            assert contrast(pal.text, background) >= 7, (pal, background)
        assert contrast(pal.caption_text, pal.caption) >= 4.5
        assert contrast(pal.caption_text if pal.dark else pal.text, pal.menu_hot) >= 4.5


def test_buttons_and_boxes_are_readable_in_every_state():
    for pal in (theme.LIGHT, theme.DARK):
        face, hover, pressed, border, text, _disabled, ring = colours.BUTTON_COLOURS[pal.dark]
        for fill in (face, hover, pressed):
            assert contrast(text, fill) >= 7
        # What shows where a button, a field or an unticked box is.
        for edge in (border, ring, colours.OUTLINE[pal.dark]):
            assert contrast(edge, pal.window) >= 3, (pal.dark, edge)


def test_filter_chips_are_readable_and_the_chosen_one_has_an_outline():
    for pal in (theme.LIGHT, theme.DARK):
        off, on = colours.CHIP_COLOURS[pal.dark]
        assert contrast(off[1], off[0]) >= 4.5 and contrast(on[1], on[0]) >= 4.5
        assert contrast(on[2], pal.window) >= 3
    assert contrast(colours.HINT_COLOUR, theme.DARK.field) >= 4.5


def test_the_icon_on_the_green_circle_is_readable():
    for pal in (theme.LIGHT, theme.DARK):
        green = colours.BUTTON_COLOURS[pal.dark][6]
        assert contrast(theme.icon_glyph_colour(pal, True, True, "#000000", "#888888"), green) >= 4.5
    assert theme.icon_glyph_colour(None, False, True, "#010101", "#888888") == "#010101"
    assert theme.icon_glyph_colour(None, False, False, "#010101", "#888888") == "#888888"


def test_high_contrast_buttons_never_leave_the_system_pair(wx_app):
    """3DLIGHT under BTNTEXT is unreadable in some high-contrast themes."""
    face, hover, pressed, border, text, _disabled, ring = theme.button_colours()
    assert face == hover == pressed and border == text == ring


@pytest.mark.parametrize("text_width", [10, 80, 400])
def test_the_painted_box_never_needs_more_room_than_windows_gives(text_width):
    """The native size: a 13-pixel box, a space and the label, whatever the
    font size or the language (a label used to lose its last letters)."""
    for height in (15, 17, 30):
        width = 13 + 4 + text_width
        box, gap = colours.check_geometry(width, height, text_width)
        assert box >= 12 and gap >= 3
        assert 1 + box + gap + text_width <= width + 1
    assert colours.check_geometry(300, 30, 60) == (18, 8)


def test_hex_to_colorref_is_bgr():
    assert colours.hex_to_colorref("#112233") == 0x332211


def test_set_theme_system_from_system_changes_nothing(monkeypatch):
    calls = []
    monkeypatch.setattr(theme, "_install_hooks", lambda: calls.append("hooks"))
    monkeypatch.setattr(theme, "_themed", {})
    monkeypatch.setattr(theme, "_palette", None)
    monkeypatch.setattr(theme, "_current_theme", "system")
    theme.set_theme("system")
    assert calls == []
    assert theme.current_theme() == "system"


def test_strip_mnemonic():
    assert theme.strip_mnemonic("Re&fresh lists") == "Refresh lists"
    assert theme.strip_mnemonic("A && B") == "A & B"


def test_field_text_only_replaces_the_hint_and_disabled_fields():
    assert theme.field_text("abc", "Search", True, False) is None
    assert theme.field_text("", "Search", True, True) is None
    assert theme.field_text("", "", True, False) is None
    assert theme.field_text("", "Search", True, False) == ("Search", True)
    assert theme.field_text("abc", "Search", False, False) == ("abc", False)
    assert theme.field_text("", "Search", False, False) == ("Search", True)


def test_ready_made_dialogs_are_coloured_before_they_are_shown(monkeypatch):
    """They have a ShowModal() of their own, which wrapping wx.Dialog's misses."""
    log = []

    def modal():
        class Modal:
            def ShowModal(self):
                log.append("shown")
                return 7
        return Modal
    names = ("Dialog", "SingleChoiceDialog", "MultiChoiceDialog", "TextEntryDialog",
             "PasswordEntryDialog", "NumberEntryDialog")
    stub = types.SimpleNamespace(
        Window=type("Window", (), {}), TopLevelWindow=type("TopLevelWindow", (), {}),
        Frame=type("Frame", (), {}), EVT_TIMER=None,
        Timer=lambda: types.SimpleNamespace(Bind=lambda *args: None, Start=lambda ms: None),
        **{name: modal() for name in names})
    monkeypatch.setattr(theme, "wx", stub)
    monkeypatch.setattr(theme, "_hooks_installed", False)
    monkeypatch.setattr(theme, "_timer", None)
    monkeypatch.setattr(theme, "_palette", theme.DARK)
    monkeypatch.setattr(theme, "theme_tree", lambda window: log.append("coloured"))
    monkeypatch.setattr(theme, "fit_on_screen", lambda window: log.append("fitted"))
    theme._install_hooks()
    for name in names:
        log.clear()
        assert getattr(stub, name)().ShowModal() == 7
        assert log == ["coloured", "fitted", "shown"], name


def test_windows_colours_are_given_again_after_a_themed_run(monkeypatch):
    """One high-contrast theme after another: "system" both times."""
    monkeypatch.setattr(theme._win32, "set_app_mode", lambda palette: None)
    monkeypatch.setattr(theme, "wx", types.SimpleNamespace(GetTopLevelWindows=lambda: []))
    monkeypatch.setattr(theme, "_palette", None)
    for themed, again in (({}, 0), ({1: 1}, 1)):
        monkeypatch.setattr(theme, "_themed", themed)
        monkeypatch.setattr(theme, "_generation", 10)
        theme.set_theme("system")
        assert theme._generation == 10 + again


def test_the_menu_bar_is_tried_once(monkeypatch):
    if sys.platform != "win32":
        pytest.skip("the theme is Windows only")
    from ui import theme_win32
    win32, tries = theme_win32.Win32(), []
    monkeypatch.setattr(theme_win32, "_make_menubar_subclass", lambda w: object())
    win32.comctl32 = types.SimpleNamespace(SetWindowSubclass=lambda *args: tries.append(1) and 0)
    win32.user32 = types.SimpleNamespace(DrawMenuBar=lambda hwnd: None)
    monkeypatch.setattr(win32, "redraw", lambda hwnd: None)
    frame = types.SimpleNamespace(GetHandle=lambda: 5)
    win32.dark_menubar(frame, theme.DARK)
    win32.dark_menubar(frame, theme.DARK)
    assert tries == [1]


# ── Native controls, in a frame the desktop never sees ───────────────────────

@pytest.fixture
def themed(wx_app, monkeypatch):
    """(frame, apply): `apply("dark")` colours the frame without installing the
    application-wide hooks or touching any other window."""
    if sys.platform != "win32":
        pytest.skip("the theme is Windows only")
    monkeypatch.setattr(theme, "_themed", {})
    monkeypatch.setattr(theme, "_painted", {})
    monkeypatch.setattr(theme._win32, "palette", None)
    for name in ("_palette", "_generation"):
        monkeypatch.setattr(theme, name, getattr(theme, name))
    frame = hidden_frame()

    def apply(name):
        theme._palette = theme._win32.palette = theme.palette_for(name)
        theme._generation += 1
        theme._theme_branch(frame, True)

    yield frame, apply
    frame.Destroy()


def _button_style(control):
    return theme._win32.user32.GetWindowLongW(control.GetHandle(), -16) & 0xF


def test_check_boxes_and_radio_buttons_stay_native(themed):
    """An owner-drawn one is announced as a button without its state (#1178)."""
    import wx
    frame, apply = themed
    box, radio = wx.CheckBox(frame, label="Box"), wx.RadioButton(frame, label="One")
    before = [_button_style(box), _button_style(radio)]
    for name in ("dark", "light", "system"):
        apply(name)
        assert [_button_style(box), _button_style(radio)] == before
        assert not theme._win32.is_owner_drawn(box.GetHandle())


def test_a_check_box_that_became_owner_drawn_is_put_back(themed):
    import wx
    frame, apply = themed
    box = wx.CheckBox(frame, label="Box")
    box.SetForegroundColour(wx.Colour("#FFFFFF"))
    assert theme._win32.is_owner_drawn(box.GetHandle())
    apply("dark")
    assert not theme._win32.is_owner_drawn(box.GetHandle())


def test_a_painted_box_keeps_following_its_label_and_font(themed):
    import wx
    frame, apply = themed
    box = wx.CheckBox(frame, label="Box")
    apply("light")
    small = box.GetBestSize()
    box.SetLabel("A much longer label than before")
    font = box.GetFont()
    font.SetPointSize(font.GetPointSize() * 2)
    box.SetFont(font)
    assert box.GetMinSize() == wx.DefaultSize
    assert box.GetBestSize().width > small.width and box.GetBestSize().height > small.height


def test_lists_are_readable_in_light_dark_and_high_contrast(themed):
    """The null colour reaches a native list as black."""
    import wx
    frame, apply = themed
    lst, tree = wx.ListCtrl(frame, style=wx.LC_REPORT), wx.TreeCtrl(frame)
    apply("dark")
    assert lst.GetBackgroundColour() == wx.Colour(theme.DARK.surface)
    apply("light")
    assert lst.GetTextColour() == wx.Colour(theme.LIGHT.text)
    apply("system")
    window = wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOW)
    text = wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOWTEXT)
    assert lst.GetBackgroundColour() == tree.GetBackgroundColour() == window
    assert lst.GetTextColour() == tree.GetForegroundColour() == text


def test_a_control_with_its_own_colours_is_left_alone(themed):
    import wx
    frame, apply = themed
    panel = wx.Panel(frame)
    panel.winzapp_keep_colours = True
    panel.SetBackgroundColour(wx.Colour("#123456"))
    apply("dark")
    assert panel.GetBackgroundColour() == wx.Colour("#123456")


def test_a_destroyed_control_is_forgotten(themed):
    """Windows gives its handle to another control, which must be painted too."""
    import wx
    frame, apply = themed
    box = wx.CheckBox(frame, label="Box")
    apply("dark")
    handle = box.GetHandle()
    assert handle in theme._themed and handle in theme._painted
    assert handle in theme._win32.painted_checks
    box.Destroy()
    assert handle not in theme._themed and handle not in theme._painted
    assert handle not in theme._win32.painted_checks


def test_a_control_is_coloured_once_per_theme(themed, monkeypatch):
    import wx
    frame, apply = themed
    wx.Panel(frame)
    apply("dark")
    calls = []
    monkeypatch.setattr(theme, "_theme_one", lambda win, pal: calls.append(win))
    assert theme._theme_branch(frame, False) is False
    assert calls == []


def test_the_native_items_of_a_radio_box_are_found(themed):
    import wx
    frame, apply = themed
    box = wx.RadioBox(frame, choices=["All", "Unread", "Groups"])
    wx.CheckBox(frame, label="after")
    items = theme._win32.radio_items(box.GetHandle(), 3)
    assert len(items) == 3 and len(set(items)) == 3
    apply("dark")
    # The walk must not paint the box's own buttons as flat radio buttons (wxWidgets 3.4 makes them children).
    assert not set(items) & set(theme._win32.painted_checks)
    apply("dark")
    theme._win32.paint_as_chips(box.GetHandle(), 3)
    box.SetSelection(1)
    assert box.GetSelection() == 1 and [box.IsItemEnabled(n) for n in range(3)] == [True] * 3


def test_the_items_of_a_radio_box_stay_native_radio_buttons(themed):
    """wxWidgets 3.4 hands the box's text colour on to its buttons, which made
    them owner-drawn: no filter chips, and wx answering for their role and state."""
    import wx
    frame, apply = themed
    box = wx.RadioBox(frame, choices=["All", "Unread", "Groups"])
    box.SetSelection(1)
    for name in ("dark", "light", "system"):
        apply(name)
        items = theme._win32.radio_items(box.GetHandle(), 3)
        assert len(items) == 3, name
        assert not any(theme._win32.is_owner_drawn(hwnd) for hwnd in items)
        # BM_GETCHECK, which is what Windows' own accessibility object reads
        assert [theme._win32.user32.SendMessageW(h, 0xF0, 0, 0) for h in items] == [0, 1, 0]
        assert box.GetSelection() == 1


def test_only_the_caption_of_a_radio_box_takes_the_text_colour(monkeypatch):
    """The same with stubs, for the wx versions whose box has no children."""
    import wx

    class Button:
        colour = None

        def SetForegroundColour(self, value):
            self.colour = value

    class Box(wx.RadioBox):
        def __init__(self):     # no window is created
            self.buttons = [Button(), Button()]

        def GetHandle(self):
            return 0

        def GetChildren(self):
            return self.buttons

        def SetForegroundColour(self, value):
            self.colour = value
            for button in self.buttons:
                button.SetForegroundColour(value)

        def Refresh(self):
            pass

    box = Box()
    theme._theme_one(box, theme.DARK)
    assert box.colour == wx.Colour(theme.DARK.text)
    assert [b.colour for b in box.buttons] == [wx.NullColour] * 2
