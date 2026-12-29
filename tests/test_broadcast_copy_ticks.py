"""A list message I sent from the phone is in every recipient's chat under the
same id: one contact's receipt must never tick another's copy."""
from core.websocket_client import WebSocketClient
from tests.test_status_update_refreshes_chat_list import _Win

ANA, BIA = "5511911110001@s.whatsapp.net", "5511911110002@s.whatsapp.net"


def _chat(jid, ids):
    return {"messages": {"messages": {"records": [
        {"key": {"id": i, "remoteJid": jid, "fromMe": True},
         "messageType": "conversation", "message": {"conversation": "oi"}}
        for i in ids]}}}


def _win():
    win = _Win()
    win.chats = {ANA: _chat(ANA, []), BIA: _chat(BIA, ["m1"])}
    return win


def _bia(win):
    return win.chats[BIA]["messages"]["messages"]["records"][0]


def _ack(**extra):
    return {"key": {"id": "m1", "remoteJid": ANA, "fromMe": True},
            "update": {"status": 3}, **extra}


def test_a_list_copy_receipt_stays_out_of_the_other_chats():
    win = _win()        # Ana's copy is not among the resident records
    win.on_message_status_update(_ack(broadcastCopy=True))
    assert "MessageUpdate" not in _bia(win) and win.db.written == []


def test_another_receipt_still_finds_the_message_in_another_chat():
    win = _win()
    win.on_message_status_update(_ack())
    assert _bia(win)["MessageUpdate"]


class _Socket:
    on_wpp_ack = WebSocketClient.on_wpp_ack
    instance_name = ""
    main_window = None

    def __init__(self):
        self.updates = []

    def _belongs_to_this_session(self, data):
        return True

    def _clean_jid(self, jid):
        return jid

    def on_messages_update(self, info):
        self.updates.append(info["data"])


def test_the_bridge_flag_reaches_the_status_update():
    socket = _Socket()
    socket.on_wpp_ack({"ack": 3, "id": "m1", "to": ANA, "broadcastCopy": True})
    socket.on_wpp_ack({"ack": 3, "id": "m2", "to": ANA})
    assert [u.get("broadcastCopy") for u in socket.updates] == [True, None]
