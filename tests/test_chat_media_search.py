from types import SimpleNamespace
from unittest.mock import Mock

import wx

from ui.dialogs.conversation_data_dialog import ConversationDataDialog
from ui.dialogs.conversation_media_search import search_media


def test_search_matches_filename_url_and_sender_without_losing_message_identity():
    mw = SimpleNamespace(chat_display_name=lambda jid: "Élodie", self_reference_label=lambda: "Me",
                         i18n=SimpleNamespace(t=lambda key: key))
    doc = {"messageType": "documentMessage", "key": {"id": "d"},
           "message": {"documentMessage": {"fileName": "Agenda.pdf"}}}
    link = {"messageType": "extendedTextMessage", "key": {"id": "u", "fromMe": True},
            "message": {"extendedTextMessage": {"canonicalUrl": "https://example.org"}}}
    jid = "peer@s.whatsapp.net"
    assert search_media(mw, jid, [doc, link], "elodie PDF") == [doc]
    assert search_media(mw, jid, [doc, link], "example.org") == [link]
    assert not search_media(mw, jid, [doc, link], "Elodie example.org")
    dialog = SimpleNamespace(_selected_media_message=lambda: link, _jid=jid, EndModal=Mock())
    ConversationDataDialog._jump_to_media(dialog, None)
    assert dialog.starred_choice.message is link
    assert dialog.starred_choice.jid == jid
    dialog.EndModal.assert_called_once_with(wx.ID_OK)
