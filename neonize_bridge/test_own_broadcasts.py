"""A message I sent from the phone through my broadcast list is filed in each
recipient's conversation, never in a conversation of the list."""
from types import SimpleNamespace as N

import pytest
from neonize.proto.waCommon.WACommon_pb2 import MessageKey
from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message, ProtocolMessage

import own_broadcasts
from test_group_receipts import jid_n, session  # noqa: F401

LIST = "1798580849@broadcast"
ANA, ANA_PN = "901@lid", "5511911110001@s.whatsapp.net"
BIA, BIA_PN = "902@lid", "5511911110002@s.whatsapp.net"
BOTH = ((ANA, ANA_PN), (BIA, BIA_PN))


def deliver(s, mid="OWN1", recipients=BOTH, message=None):
    import neonize.events as nev
    source = N(Chat=jid_n(LIST), Sender=jid_n("999@lid"), SenderAlt=jid_n("@lid"),
               IsFromMe=True, IsGroup=True, BroadcastRecipients=[
                   N(LID=jid_n(lid), PN=jid_n(pn)) for lid, pn in recipients])
    s.handlers[nev.MessageEv](s.client, N(
        UnavailableRequestID="", Message=message or Message(conversation="hello"),
        Info=N(ID=mid, Timestamp=1_700_000_000, Pushname="", MessageSource=source)))


def receipt(s, kind, who, mid="OWN1"):
    s.receipt(s.client, N(
        Type={"DELIVERED": 1, "READ": 4}[kind], MessageIDs=[mid], Timestamp=1_700_000_100,
        MessageSource=N(Chat=jid_n(LIST), Sender=jid_n(who), IsFromMe=False)))


def shown(s):
    return [d["response"]["id"]["remote"] for n, d in s.emitted if n == "received-message"]


def ack_in(s, chat):
    return s.db.for_response(s.db.messages(chat, 5))[0]["ack"]


def test_each_recipient_gets_it_and_no_list_conversation_is_made(session):
    session.db.chat(ANA_PN, name="Ana")     # her conversation is under the number
    deliver(session)
    assert shown(session) == ["5511911110001@c.us", BIA]
    for chat in (ANA_PN, BIA):
        (stored,) = session.db.messages(chat, 5)
        assert stored["fromMe"] and stored["id"]["remote"] in shown(session)
        assert stored["broadcastList"] == LIST
        assert session.db.unread(chat) == 0
    assert not session.db.chat_exists(LIST) and not session.db.chat_exists(ANA)


def test_the_tick_and_the_reactions_of_a_copy_are_only_its_contacts(session):
    deliver(session)
    session.emitted.clear()
    receipt(session, "READ", ANA)
    assert [d["to"] for n, d in session.emitted if n == "onack"] == [ANA]
    assert (ack_in(session, ANA), ack_in(session, BIA)) == (3, 1)
    session.db.react("OWN1", BIA, "👍")
    assert session.reactions_wpp(f"true_{ANA}_OWN1")["reactions"] == []
    assert len(session.reactions_wpp(f"true_{BIA}_OWN1")["reactions"]) == 1


def test_with_no_recipient_named_the_receipts_file_it(session):
    deliver(session, recipients=())
    assert shown(session) == [] and not session.db.chat_exists(LIST)
    receipt(session, "DELIVERED", ANA)
    receipt(session, "READ", ANA)
    receipt(session, "DELIVERED", BIA)
    assert shown(session) == [ANA, BIA]
    assert sorted(chat for chat, _ in session.db.copies("OWN1")) == [LIST, ANA, BIA]
    assert (ack_in(session, ANA), ack_in(session, BIA)) == (3, 2)
    assert not session.db.chat_exists(LIST)


def test_a_receipt_of_an_unknown_message_files_nothing(session):
    receipt(session, "DELIVERED", ANA, mid="NOPE")
    assert shown(session) == [] and not session.db.chat_exists(ANA)


def test_deleting_it_for_everyone_on_the_phone_deletes_every_copy(session):
    deliver(session)
    revoke = Message(protocolMessage=ProtocolMessage(
        type=ProtocolMessage.REVOKE, key=MessageKey(ID="OWN1", remoteJID=LIST, fromMe=True)))
    deliver(session, mid="DEL1", recipients=(), message=revoke)
    for chat in (ANA, BIA):
        assert session.db.wpp_message("OWN1", chat)["type"] == "revoked"
        assert session.db.wpp_message("OWN1", chat)["id"]["remote"] == chat
    assert not session.db.chat_exists(LIST)


def test_a_change_in_one_conversation_stays_there(session):
    deliver(session)
    session.db.delete_message("OWN1", only_chat=session.db.copy_chat("OWN1", ANA))
    assert [chat for chat, _ in session.db.copies("OWN1")] == [BIA]


def test_the_contacts_other_address_changes_only_their_copy(session):
    session.db.chat(ANA_PN, name="Ana")     # filed under the number, asked by LID
    deliver(session)
    assert session.db.wpp_message("OWN1", ANA)["id"]["remote"] == "5511911110001@c.us"
    session.db.change_message("OWN1", only_chat=session.db.copy_chat("OWN1", ANA), star=True)
    assert not session.db.wpp_message("OWN1", BIA).get("star")
    session.db.delete_message("OWN1", only_chat=session.db.copy_chat("OWN1", ANA))
    assert [chat for chat, _ in session.db.copies("OWN1")] == [BIA]
    session.db.delete_message("OWN1", only_chat=session.db.copy_chat("OWN1", ANA))
    assert [chat for chat, _ in session.db.copies("OWN1")] == [BIA]


def test_what_was_done_to_one_copy_does_not_reach_a_later_one(session):
    deliver(session, recipients=())
    receipt(session, "DELIVERED", ANA)
    session.db.delete_message("OWN1", only_chat=session.db.copy_chat("OWN1", ANA))
    receipt(session, "DELIVERED", BIA)
    assert session.db.wpp_message("OWN1", BIA)["id"]["remote"] == BIA
    assert sorted(chat for chat, _ in session.db.copies("OWN1")) == [LIST, BIA]


def test_a_copys_tick_says_it_is_one(session):
    deliver(session)
    session.emitted.clear()
    receipt(session, "READ", ANA)
    assert [d.get("broadcastCopy") for n, d in session.emitted if n == "onack"] == [True]


@pytest.mark.parametrize("recipients", [BOTH, ()])     # named, or by receipt
def test_a_copy_is_neither_edited_nor_deleted_for_everyone(session, recipients):
    deliver(session, recipients=recipients)
    if not recipients:
        receipt(session, "DELIVERED", ANA)
    assert session.edit(f"true_{ANA}_OWN1", "other") is False
    assert session.delete_for_everyone(f"true_{ANA}_OWN1") is False


def test_history_moves_my_list_messages_to_whoever_received_them(session):
    w = {"id": {"id": "H1", "remote": LIST, "fromMe": True}, "fromMe": True, "t": 5}
    other = {"id": {"id": "H2", "remote": LIST, "fromMe": True}, "fromMe": True, "t": 6}
    conversation = N(messages=[
        N(message=N(key=N(ID="H1"), userReceipt=[N(userJID=ANA_PN), N(userJID=BIA)])),
        N(message=N(key=N(ID="H2"), userReceipt=[]))])
    rows = own_broadcasts.history_rows(
        session, LIST, [(LIST, w, None), (LIST, other, None)], conversation)
    assert [(chat, m["id"]["id"]) for chat, m, _ in rows] == [
        (ANA_PN, "H1"), (BIA, "H1"), (LIST, "H2")]
    assert rows[0][1]["broadcastRecipient"] == ["5511911110001@c.us"]
