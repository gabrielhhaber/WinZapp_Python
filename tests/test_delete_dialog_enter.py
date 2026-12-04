"""Issue #1045: Enter deletes from the scope dialog's radio buttons, and a
delete that can only be "for me" needs no dialog when the confirmation is off."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import wx

from core.utils import DEFAULT_SETTINGS
from ui.conversation_panel.delete_dialog_keys import (
    delete_needs_dialog, enter_confirms_delete)
from ui.conversations import ConversationsPanel

JID = "5511999999999@s.whatsapp.net"


@pytest.mark.parametrize("key", [wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER])
def test_enter_on_a_radio_button_or_box_deletes(key):
    assert enter_confirms_delete(key, focus_is_button=False) is True


@pytest.mark.parametrize("key", [wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER])
def test_enter_on_a_button_keeps_its_own_meaning(key):
    assert enter_confirms_delete(key, focus_is_button=True) is False


@pytest.mark.parametrize("key", [wx.WXK_TAB, wx.WXK_SPACE, wx.WXK_ESCAPE, ord("A")])
def test_other_keys_are_left_alone(key):
    assert enter_confirms_delete(key, focus_is_button=False) is False


@pytest.mark.parametrize("can_choose,confirm,shown", [
    (True, True, True),
    (True, False, True),    # a real choice is never skipped
    (False, True, True),
    (False, False, False),  # only "for me", no confirmation: delete at once
])
def test_the_dialog_is_skipped_only_with_no_choice_and_no_confirmation(can_choose, confirm, shown):
    assert delete_needs_dialog(can_choose, confirm) is shown


class _Panel:
    _confirm_local_delete = ConversationsPanel._confirm_local_delete
    _delete_media_default = ConversationsPanel._delete_media_default

    def __init__(self, ui):
        self.main_window = SimpleNamespace(settings={"user_interface": ui})

    def _confirm_local_only_delete(self, count):
        raise AssertionError("no prompt expected")


def _image():
    return {"key": {"id": "m", "fromMe": True, "remoteJid": JID}, "messageType": "imageMessage"}


@pytest.mark.parametrize("keep_media", [True, False])
def test_the_me_chat_deletes_without_a_prompt_when_confirmation_is_off(keep_media):
    """The media choice follows the Settings default, not a dialog."""
    panel = _Panel({"confirm_delete_message": False, "delete_media_from_phone": keep_media})
    assert panel._confirm_local_delete([_image()]) == (True, keep_media)


def test_the_setting_is_shipped_on():
    assert DEFAULT_SETTINGS["user_interface"]["confirm_delete_message"] is True
    shipped = json.loads((Path(__file__).resolve().parents[1] / "client" / "data"
                          / "settings_default.json").read_text(encoding="utf-8"))
    assert shipped["user_interface"]["confirm_delete_message"] is True
