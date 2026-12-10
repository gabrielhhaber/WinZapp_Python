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
