"""Ask for the name of a chat with a bot (core/bot_chat_rename.py)."""

import wx

from account_ui import relabel_stock_buttons
from core import bot_chat_rename


def ask_bot_chat_name(parent, mw, jid: str, current: str) -> bool:
    """Show the prompt and apply the answer. True when the name changed."""
    i18n = mw.i18n
    title = i18n.t("rename_chat").replace("&", "")
    value = (current or "").lstrip("~")
    while True:
        dlg = wx.TextEntryDialog(parent, i18n.t("rename_chat_prompt"), title, value)
        relabel_stock_buttons(dlg, i18n)
        answer = dlg.ShowModal()
        value = dlg.GetValue()
        dlg.Destroy()
        if answer != wx.ID_OK:
            return False
        result = bot_chat_rename.apply_name(mw, jid, value)
        if result != bot_chat_rename.INVALID:
            return result != bot_chat_rename.UNCHANGED
        wx.MessageBox(i18n.t("rename_chat_invalid"), title, wx.OK | wx.ICON_WARNING, parent)
