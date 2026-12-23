"""Renaming a chat with a bot (core/bot_chat_rename.py)."""

from unittest.mock import MagicMock, create_autospec

import wx

from core import bot_chat_rename as rename
from ui.dialogs import rename_bot_chat

BOT = "867051314767696@bot"


def _mw(contacts=None):
    mw = MagicMock()
    mw.contacts = contacts or {}
    mw._normalize_jid = lambda jid: jid
    mw._is_bad_contact_name = lambda name: name.isdigit()
    return mw


def test_only_bot_chats_can_be_renamed():
    assert rename.can_rename(BOT)
    assert rename.can_rename("13135550002@s.whatsapp.net")
    assert not rename.can_rename("5511999999999@s.whatsapp.net")
    assert not rename.can_rename("123@g.us")


def test_name_is_saved_under_the_bot_jid():
    mw = _mw()
    assert rename.apply_name(mw, BOT, "  Meu   assistente ") == rename.RENAMED
    jid, entry = mw.save_local_contact.call_args.args
    assert jid == BOT
    assert entry["name"] == "Meu assistente" and entry["isSaved"]


def test_blank_restores_a_custom_name():
    mw = _mw({BOT: {"name": "Zé", "isSaved": True}})
    assert rename.apply_name(mw, BOT, " ") == rename.RESTORED
    mw.remove_local_contact.assert_called_once_with(BOT)


def test_blank_leaves_whatsapps_own_name_alone():
    mw = _mw({BOT: {"name": "Meta AI"}})
    assert rename.apply_name(mw, BOT, "") == rename.UNCHANGED
    mw.remove_local_contact.assert_not_called()


def test_a_name_the_app_would_not_show_is_refused():
    mw = _mw()
    assert rename.apply_name(mw, BOT, "12345") == rename.INVALID
    mw.save_local_contact.assert_not_called()


def test_the_prompt_only_uses_what_wx_offers(monkeypatch):
    # autospec: a method wx.TextEntryDialog does not have raises, with no window.
    dialog_class = create_autospec(wx.TextEntryDialog)
    dialog_class.return_value.ShowModal.return_value = wx.ID_OK
    dialog_class.return_value.GetValue.return_value = "Meu assistente"
    monkeypatch.setattr(rename_bot_chat.wx, "TextEntryDialog", dialog_class)
    mw = _mw()
    assert rename_bot_chat.ask_bot_chat_name(None, mw, BOT, "~Muse")
    mw.save_local_contact.assert_called_once()
    dialog_class.return_value.Destroy.assert_called_once()
