"""Group invitations received in a chat (core/group_invites.py): they used to
show as an empty chat (issue 1160); now as a row naming the group, and Enter
opens the join dialog."""
import types

from core import group_invites as gi


def wpp(**fields):
    base = {"type": "groups_v4_invite",
            "inviteGrp": {"server": "g.us", "user": "120363000000000002",
                          "_serialized": "120363000000000002@g.us"},
            "inviteGrpName": "Amigos", "inviteCode": "AbCdEfGhIjKlMn", "caption": "Entra!",
            "inviteCodeExp": 1900000000}
    base.update(fields)
    return base


def i18n():
    return types.SimpleNamespace(t=lambda key: {
        "group_invite_row": "Convite para entrar no grupo {name}",
        "unknown_group": "Grupo sem nome"}.get(key, key))


def test_wpp_invitation_becomes_the_clients_message():
    client_type, content = gi.from_wpp("groups_v4_invite", wpp())
    assert client_type == gi.GROUP_INVITE
    assert content == {gi.GROUP_INVITE: {
        "groupJid": "120363000000000002@g.us", "groupName": "Amigos",
        "inviteCode": "AbCdEfGhIjKlMn", "caption": "Entra!", "inviteExpiration": 1900000000}}


def test_the_bridge_shape_with_text_ids_and_body_is_read_too():
    _t, content = gi.from_wpp("groups_v4_invite", wpp(
        inviteGrp="1@g.us", caption="", body="Venha", inviteCodeExp=0))
    body = content[gi.GROUP_INVITE]
    assert body["groupJid"] == "1@g.us" and body["caption"] == "Venha"
    assert "inviteExpiration" not in body


def test_other_types_are_not_invitations():
    assert gi.from_wpp("chat", {"body": "oi"}) is None
    assert gi.from_wpp("groups_v4_invite", None) is None


def test_row_and_link():
    _t, content = gi.from_wpp("groups_v4_invite", wpp())
    msg = {"messageType": gi.GROUP_INVITE, "message": content}
    assert gi.row_text(i18n(), msg) == "Convite para entrar no grupo Amigos. Entra!"
    assert gi.link_of(msg) == "https://chat.whatsapp.com/AbCdEfGhIjKlMn"


def test_no_name_and_a_bad_code_still_give_a_row_but_no_link():
    _t, content = gi.from_wpp("groups_v4_invite", wpp(inviteGrpName="", caption="", inviteCode="x/../y"))
    msg = {"messageType": gi.GROUP_INVITE, "message": content}
    assert gi.row_text(i18n(), msg) == "Convite para entrar no grupo Grupo sem nome"
    assert gi.link_of(msg) == ""
    assert gi.link_of({"messageType": "conversation"}) == ""


def test_the_normalizer_keeps_it():
    """A raw WPPConnect invitation goes through the socket's normalizer and
    comes out as the client's message, not as an empty one."""
    from core.websocket_client import WebSocketClient

    class Normalizer:
        _normalize_wpp_message = WebSocketClient._normalize_wpp_message
        _clean_jid = WebSocketClient._clean_jid

    raw = {"id": "false_777@lid_3EB0CCCCCCCCCCCCCCCC", "t": 1790000200, "from": "777@lid",
           "to": "999@lid", "fromMe": False, "body": "",
           "chatId": {"server": "lid", "user": "777", "_serialized": "777@lid"}, **wpp()}
    kept = Normalizer()._normalize_wpp_message(raw)
    assert kept["messageType"] == gi.GROUP_INVITE
    assert kept["message"][gi.GROUP_INVITE]["inviteCode"] == "AbCdEfGhIjKlMn"


def test_it_counts_as_a_message_and_has_a_notification_text():
    from main_window.chat_list import ChatListMixin
    from core.notification_manager import format_notification_body
    _t, content = gi.from_wpp("groups_v4_invite", wpp())
    msg = {"messageType": gi.GROUP_INVITE, "message": content, "key": {"id": "X"}}
    assert ChatListMixin._counts_as_last_message(msg)
    window = types.SimpleNamespace(settings={})
    assert format_notification_body(msg, window, i18n()) == "Convite para entrar no grupo Amigos. Entra!"
