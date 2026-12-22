"""Colour theme setting (client/ui/theme.py): pure helpers only, no window."""

import ui.theme as theme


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


def test_text_contrasts_with_every_background():
    def luminance(hex_colour):
        channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    def contrast(a, b):
        la, lb = sorted((luminance(a), luminance(b)), reverse=True)
        return (la + 0.05) / (lb + 0.05)

    # WCAG AAA (7:1) for body text: the theme is meant for low-vision users.
    for pal in (theme.LIGHT, theme.DARK):
        for background in (pal.window, pal.surface, pal.field):
            assert contrast(pal.text, background) >= 7, (pal, background)
        assert contrast(pal.caption_text, pal.caption) >= 4.5


def test_hex_to_colorref_is_bgr():
    assert theme.hex_to_colorref("#112233") == 0x332211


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
