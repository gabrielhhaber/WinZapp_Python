"""wx.TextEntryDialog labels its own OK and Cancel in English whatever WinZapp's
language: every place that opens one relabels them. No window is built."""
from types import SimpleNamespace as NS
from unittest.mock import create_autospec

import pytest
import wx

from ui.conversation_panel.message_labels import MessageLabelsMixin
from ui.dialogs.channel_admins import ChannelAdminsDialog
from ui.dialogs.channels import ChannelsPanel
from ui.dialogs.chat_lists import WhatsAppListsDialog
from ui.dialogs.member_tags_tab import MemberTagsMixin
from ui.dialogs.order_dialog import OrderDialog

I18N = NS(t=lambda key: f"<{key}>")
WINDOW = NS(_i18n=I18N, main_window=NS(i18n=I18N), _mw=NS(i18n=I18N), GetTitle=lambda: "title",
            _refused_while_busy=lambda: False, _current=lambda: True)

ASKS = {
    "member tag": lambda: MemberTagsMixin._ask_member_tag(WINDOW, ""),
    "message label": lambda: MessageLabelsMixin._ask_message_label(WINDOW, ""),
    "channel invitation": lambda: ChannelAdminsDialog._invite_person(WINDOW, "1@lid", "Ana"),
    "channel link": lambda: ChannelsPanel._on_by_link(WINDOW),
    "chat list": lambda: WhatsAppListsDialog._ask_list_name(WINDOW),
    "order note": lambda: OrderDialog._ask_note(WINDOW, "prompt"),
}


@pytest.mark.parametrize("place", ASKS)
def test_the_buttons_are_in_the_language_of_winzapp(monkeypatch, place):
    labels = {}
    dialog = create_autospec(wx.TextEntryDialog)
    asked = dialog.return_value
    asked.__enter__.return_value = asked
    asked.FindWindow.side_effect = lambda which: NS(SetLabel=lambda text: labels.__setitem__(which, text))

    def show():
        assert labels == {wx.ID_OK: "<ok>", wx.ID_CANCEL: "<cancel>"}   # before it is read
        return wx.ID_CANCEL
    asked.ShowModal.side_effect = show
    monkeypatch.setattr(wx, "TextEntryDialog", dialog)
    ASKS[place]()
    assert asked.ShowModal.called
