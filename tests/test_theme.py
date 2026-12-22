"""Colour theme (client/ui/theme.py, theme_colours.py): the colours and the
rules, and what happens to native controls inside a hidden frame."""

import sys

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
    monkeypatch.setattr(theme, "_palette", None)
    monkeypatch.setattr(theme, "_current_theme", "system")
    theme.set_theme("system")
    assert calls == []
    assert theme.current_theme() == "system"


def test_message_row_kind():
    from ui.whatsapp_layout import message_row_kind
    assert message_row_kind({"key": {"id": "a", "fromMe": True}}) == "out"
    assert message_row_kind({"key": {"id": "a", "fromMe": False}}) == "in"
    assert message_row_kind({"key": {}}) is None
    assert message_row_kind(None) is None


def test_group_button_runs():
    from ui.whatsapp_layout import group_button_runs
    assert group_button_runs(["x", "button", "button", "x", "button"]) == [[0], [1, 2], [3], [4]]
    assert group_button_runs([]) == []


def test_group_button_rows_moves_hidden_items_after_the_row():
    from ui.whatsapp_layout import group_button_rows
    assert group_button_rows(["button", "hidden", "button", "x"]) == [([0, 2], [1]), ([3], [])]
    assert group_button_rows(["hidden", "button"]) == [([0], []), ([1], [])]


def test_header_texts_put_the_chat_name_first():
    from ui.whatsapp_layout import header_texts
    assert header_texts("Book club", "Book club, 5 participants", "Group info") == ("Book club", "5 participants")
    assert header_texts("Ana", "Ana", "Contact info") == ("Ana", "Contact info")
    assert header_texts("", "", "Group info") == ("Group info", "")


def test_strip_mnemonic():
    assert theme.strip_mnemonic("Re&fresh lists") == "Refresh lists"
    assert theme.strip_mnemonic("A && B") == "A & B"


def test_wa_view_helpers():
    from ui import wa_views
    assert wa_views.initials("Ana Silva") == "AS"
    assert wa_views.initials("~Walker") == "W"
    assert wa_views.initials("") == ""
    assert wa_views.short_time("11/16/2026 08:13 PM") == "11/16/2026"
    assert wa_views.short_time("20:13") == "20:13"
    assert wa_views.tick_level({"ack": 3}) == 3
    assert wa_views.tick_level({"status": "DELIVERY_ACK"}) == 2
    assert wa_views.tick_level({"_local_pending": True}) == 0
    assert wa_views.tick_level({"_send_failed": True}) == -1
    assert wa_views.wrap_text("aa bb cc", 5, len) == ["aa bb", "cc"]
    assert wa_views.wrap_text("abcdefgh", 3, len) == ["abc", "def", "gh"]
    assert wa_views.avatar_colour("x") == wa_views.avatar_colour("x")


def test_row_text_splitting():
    from ui import wa_views
    assert wa_views.split_row_text("Ana: incoming voice call, 11/16/2026 08:13 PM") == (
        "Ana", "incoming voice call, 11/16/2026 08:13 PM")
    assert wa_views.split_row_text("no colon here") == ("no colon here", "")
    assert wa_views.split_when("incoming voice call, 11/16/2026 08:13 PM") == ("incoming voice call", "11/16/2026")
    assert wa_views.split_when("just text") == ("just text", "")


def test_avatar_helpers():
    from ui import wa_views
    assert wa_views.avatar_wanted("5550100@c.us")
    assert wa_views.avatar_wanted("123@g.us")
    assert not wa_views.avatar_wanted("status@broadcast")
    assert not wa_views.avatar_wanted("")
    alpha = wa_views.circle_alpha(10)
    assert len(alpha) == 100 and alpha[0] == 0 and alpha[55] == 255


def test_active_nav_key_follows_the_shown_panel():
    from ui.wa_views import active_nav_key
    assert active_nav_key(lambda a: a == "calls_panel") == "calls"
    assert active_nav_key(lambda a: a == "status_panel") == "status"
    assert active_nav_key(lambda a: False) == "conversations"


def test_avatar_memory_is_bounded(monkeypatch):
    from ui import wa_views
    monkeypatch.setattr(wa_views, "MAX_BITMAPS", 2)
    cache = object.__new__(wa_views.AvatarCache)
    cache._bitmaps = {}
    for number in range(4):
        cache._remember(f"{number}@c.us", 49, None)
    assert list(cache._bitmaps) == [("2@c.us", 49), ("3@c.us", 49)]


def test_field_text_only_replaces_the_hint_and_disabled_fields():
    assert theme.field_text("abc", "Search", True, False) is None
    assert theme.field_text("", "Search", True, True) is None
    assert theme.field_text("", "", True, False) is None
    assert theme.field_text("", "Search", True, False) == ("Search", True)
    assert theme.field_text("abc", "Search", False, False) == ("abc", False)
    assert theme.field_text("", "Search", False, False) == ("Search", True)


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
    theme._win32.paint_as_chips(box.GetHandle(), 3)
    box.SetSelection(1)
    assert box.GetSelection() == 1 and [box.IsItemEnabled(n) for n in range(3)] == [True] * 3
