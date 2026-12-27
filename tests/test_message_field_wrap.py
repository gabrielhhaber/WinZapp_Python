"""Settings > Messages: the message field wraps so Up/Down move by line."""
import wx

from core.utils import DEFAULT_SETTINGS
from ui.conversation_panel.composer import message_field_style


def _wraps(settings):
    return not message_field_style(settings) & wx.TE_DONTWRAP


def test_default_keeps_paragraph_navigation():
    assert DEFAULT_SETTINGS["user_interface"]["message_field_wrap"] is False
    assert not _wraps({})
    assert not _wraps({"user_interface": {"message_field_wrap": False}})


def test_opt_in_wraps_the_field():
    assert _wraps({"user_interface": {"message_field_wrap": True}})


def test_always_multiline_and_enter_processed():
    for value in (False, True):
        style = message_field_style({"user_interface": {"message_field_wrap": value}})
        assert style & wx.TE_MULTILINE and style & wx.TE_PROCESS_ENTER


def test_garbage_setting_is_treated_as_off():
    assert not _wraps({"user_interface": {"message_field_wrap": "yes"}})
    assert not _wraps({"user_interface": None})


# ── characters per line ────────────────────────────────────────────────────
from core.wrapped_text import (  # noqa: E402
    DEFAULT_WRAP_COLUMNS, WRAP_COLUMNS_RANGE, field_max_width,
    message_field_columns, message_viewer_columns, switch_wrap, viewer_text,
    wrap_columns,
)


def test_both_columns_default_to_100():
    ui = DEFAULT_SETTINGS["user_interface"]
    assert ui["message_field_wrap_columns"] == 100
    assert ui["message_viewer_wrap_columns"] == 100
    assert message_field_columns({}) == message_viewer_columns({}) == 100


def test_the_two_settings_are_independent():
    settings = {"user_interface": {
        "message_field_wrap_columns": 60, "message_viewer_wrap_columns": 150}}
    assert message_field_columns(settings) == 60
    assert message_viewer_columns(settings) == 150


def test_columns_are_clamped_and_garbage_falls_back():
    low, high = WRAP_COLUMNS_RANGE
    assert wrap_columns(1) == low
    assert wrap_columns(10**6) == high
    assert wrap_columns("80") == 80
    for bad in (None, "abc", True, [], {}):
        assert wrap_columns(bad) == DEFAULT_WRAP_COLUMNS
    assert message_field_columns({"user_interface": None}) == DEFAULT_WRAP_COLUMNS


def test_viewer_text_wraps_at_the_given_width():
    text = " ".join(["word"] * 30)
    narrow = viewer_text(text, True, 30)
    assert max(len(line) for line in narrow.split("\n")) <= 30
    assert len(narrow) == len(text)
    assert narrow.count("\n") > viewer_text(text, True, 100).count("\n")


def test_switch_wrap_uses_the_viewer_setting():
    settings = {"user_interface": {"message_viewer_wrap_columns": 30}}
    shown, _ = switch_wrap(settings, " ".join(["word"] * 30), True, 0)
    assert max(len(line) for line in shown.split("\n")) <= 30


def test_field_max_width_adds_the_chrome():
    assert field_max_width(700, 100, 30) == 730
    assert field_max_width(-5, 100, -3) == 0
