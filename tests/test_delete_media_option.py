"""Deleting a media message: keep its file on the phone, or remove it too.

WhatsApp Web's delete dialog has a "Delete file from your phone" box for media
messages, checked by default, and passes it on as clearMedia. Read from the
page itself over CDP (2026-10): the dialog's state is ``useWAWebToggle(!0)``,
the box is shown when a message of the selection is a media message that is
not a sticker, and WPP.chat.deleteMessage(chat, ids, deleteMediaInDevice,
revoke) hands it to Cmd.sendDeleteMsgs / Cmd.sendRevokeMsgs.

WinZapp never sent the field, and the library underneath defaults it to true
(``deleteMessage(chatId, messageId, onlyLocal = false, deleteMediaInDevice =
true)``), so every delete also removed the file from the phone with no way to
keep it. The box now exists, starts checked (nothing changes for someone who
never touches it), and its value is always sent explicitly.

ConversationsPanel and MainWindow cannot be built without a wx.App, so their
methods are bound onto stubs.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from main_window import message_actions as window_actions
from main_window.message_actions import MessageActionsMixin
from ui.conversation_panel.media_paths import any_phone_media

JID = "5511999999999@s.whatsapp.net"
KEY = {"id": "ABC", "fromMe": True, "remoteJid": JID}


def _msg(message_type, msg_id="m1"):
    return {"key": {"id": msg_id, "fromMe": True, "remoteJid": JID}, "messageType": message_type}


# ── which messages have a file on the phone ──────────────────────────────────


@pytest.mark.parametrize("message_type", ["imageMessage", "videoMessage", "audioMessage",
                                          "documentMessage"])
def test_a_photo_video_audio_or_document_has_a_file_on_the_phone(message_type):
    assert any_phone_media([_msg(message_type)]) is True


@pytest.mark.parametrize("message_type", ["conversation", "extendedTextMessage",
                                          "stickerMessage", "contactMessage",
                                          "pollCreationMessage", "protocolMessage", ""])
def test_text_stickers_and_the_rest_do_not(message_type):
    """A sticker is the one media type WhatsApp Web leaves out too."""
    assert any_phone_media([_msg(message_type)]) is False


def test_one_media_message_in_a_selection_is_enough():
    assert any_phone_media([_msg("conversation"), _msg("imageMessage", "m2")]) is True
    assert any_phone_media([]) is False
    assert any_phone_media([None, "x", {}]) is False


# ── what reaches the server ──────────────────────────────────────────────────


class _Window:
    delete_message_for_me = MessageActionsMixin.delete_message_for_me
    delete_message_for_everyone = MessageActionsMixin.delete_message_for_everyone
    wpp_server, wpp_port, token = "http://localhost", 6300, "tok"
    _phone_to_lid = {}

    def _serialize_msg_id(self, chat_jid, key):
        return f"true_{chat_jid}_{key['id']}"


@pytest.fixture
def post(monkeypatch):
    sent = Mock(return_value=SimpleNamespace(status_code=200, text=""))
    monkeypatch.setattr(window_actions, "api_post", sent)
    return sent


@pytest.mark.parametrize("method,only_local", [("delete_message_for_me", True),
                                               ("delete_message_for_everyone", False)])
def test_the_choice_is_always_sent_and_defaults_to_removing_the_file(post, method, only_local):
    """Explicit even when true: left out, the field would be decided by a
    default two layers down that the user never sees."""
    window = _Window()

    assert getattr(window, method)(JID, KEY)
    payload = post.call_args.kwargs["json"]
    assert payload["deleteMediaInDevice"] is True
    assert payload["onlyLocal"] is only_local

    assert getattr(window, method)(JID, KEY, delete_media=False)
    assert post.call_args.kwargs["json"]["deleteMediaInDevice"] is False


def test_the_server_route_hands_the_field_to_whatsapp():
    """Structural, on the patched route: deleteMediaInDevice goes to
    deleteMessageWithResult() as its fourth argument, before onlyLocal (upstream
    2.10.86's order; the page turns onlyLocal into `revoke`)."""
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "client" / "api_patches" / "src"
              / "controller" / "deviceController.ts").read_text(encoding="utf-8")
    call = source[source.index("await deleteMessageWithResult("):]
    call = call[:call.index(");")]
    assert [part.strip() for part in call.split("(", 1)[1].split(",") if part.strip()] == [
        "req.client.page", "phone[0]", "messageId", "deleteMediaInDevice", "onlyLocal"]


# ── the flow passing the choice on ───────────────────────────────────────────


def _flow(*msgs, **window):
    from tests.delete_flow_stub import FlowPanel
    return FlowPanel(JID, messages=msgs, **window)


def _image(**key):
    m = _msg("imageMessage")
    m["key"].update(key)
    return m


@pytest.mark.parametrize("delete_media", [True, False])
def test_delete_for_me_carries_the_choice(delete_media, monkeypatch):
    from tests.delete_flow_stub import run_delete
    from ui.conversation_panel.delete_dialog import DeleteDecision
    panel = _flow(_image(id="m1", fromMe=False))
    run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0),
               answer=DeleteDecision(True, False, delete_media))
    assert [c[2] for c in panel.main_window.local] == [delete_media]


@pytest.mark.parametrize("delete_media", [True, False])
def test_delete_for_everyone_carries_the_choice(delete_media, monkeypatch):
    from tests.delete_flow_stub import run_delete
    from ui.conversation_panel.delete_dialog import DeleteDecision
    panel = _flow(_image(id="m1", fromMe=True))
    run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0),
               answer=DeleteDecision(True, True, delete_media))
    assert [c[2] for c in panel.main_window.everyone] == [delete_media]


def test_a_selection_carries_the_choice_to_every_request(monkeypatch):
    from tests.delete_flow_stub import run_delete
    from ui.conversation_panel.delete_dialog import DeleteDecision
    msgs = [_image(id="a", fromMe=True), _image(id="b", fromMe=True)]
    panel = _flow(*msgs)
    run_delete(panel, monkeypatch, lambda: panel._delete_messages(msgs),
               answer=DeleteDecision(True, True, False))
    assert [c[2] for c in panel.main_window.everyone] == [False, False]


def test_the_dialog_is_built_with_the_box_only_for_media():
    from ui.conversation_panel.media_paths import any_phone_media
    assert any_phone_media([_msg("videoMessage")])
    assert not any_phone_media([_msg("conversation")])


# ── how the box starts: Settings > Interface ─────────────────────────────────

KEEP = {"user_interface": {"delete_media_from_phone": False}}


def _panel_with(settings):
    from tests.delete_flow_stub import FlowPanel
    panel = FlowPanel(JID)
    panel.main_window.settings = settings
    return panel


def test_the_box_starts_checked_unless_the_setting_says_otherwise():
    assert _panel_with({})._delete_media_default() is True
    assert _panel_with({"user_interface": {}})._delete_media_default() is True
    assert _panel_with(KEEP)._delete_media_default() is False


def test_the_setting_decides_how_the_dialog_starts(monkeypatch):
    """The dialog is handed the Settings default as the starting state of the box."""
    from tests.delete_flow_stub import run_delete
    from ui.conversation_panel.delete_dialog import DeleteDecision
    seen = []
    panel = _flow(_image(id="m1", fromMe=False), ui={"delete_media_from_phone": False})
    monkeypatch.setattr("ui.conversation_panel.delete_flow.show_delete_dialog",
                        lambda parent, i18n, plan, msgs, media_default: (
                            seen.append(media_default) or DeleteDecision(False)))
    panel._on_menu_delete_message(0)
    assert seen == [False]


def test_the_setting_is_a_shipped_default_that_is_on():
    """On is what WinZapp did before the box existed, so an existing
    installation that never opens Settings keeps its behaviour."""
    import json
    from pathlib import Path

    from core.utils import DEFAULT_SETTINGS

    assert DEFAULT_SETTINGS["user_interface"]["delete_media_from_phone"] is True
    shipped = json.loads((Path(__file__).resolve().parents[1] / "client" / "data"
                          / "settings_default.json").read_text(encoding="utf-8"))
    assert shipped["user_interface"]["delete_media_from_phone"] is True
