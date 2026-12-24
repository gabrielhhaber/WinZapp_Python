"""A contact's broadcast list message is filed in our conversation with them."""
from types import SimpleNamespace as N

import pytest
from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message

import broadcast_lists
from test_group_receipts import session, jid_n

LIST = "5511000000000@broadcast"
SENDER = "901@lid"
SENDER_PN = "5511911110001@s.whatsapp.net"


def deliver(s, mid="LIST1", sender=SENDER, sender_alt=SENDER_PN, mine=False):
    import neonize.events as nev
    message = Message(conversation="hello")
    source = N(Chat=jid_n(LIST), Sender=jid_n(sender), SenderAlt=jid_n(sender_alt),
               IsFromMe=mine, IsGroup=True)
    s.handlers[nev.MessageEv](s.client, N(
        UnavailableRequestID="", Message=message,
        Info=N(ID=mid, Timestamp=1_700_000_000, Pushname="", MessageSource=source)))


@pytest.mark.parametrize("known, expected", [
    ((), SENDER), ((SENDER_PN,), SENDER_PN), ((SENDER, SENDER_PN), SENDER)])
def test_the_sender_conversation_that_exists_wins(known, expected):
    existing = lambda jid: jid if jid in known else ""
    assert broadcast_lists.sender_chat(existing, SENDER, SENDER_PN) == expected


def test_a_received_list_message_is_stored_in_the_sender_conversation(session):
    deliver(session)
    stored = session.db.wpp_message("LIST1")
    assert stored["id"]["remote"] == SENDER
    assert stored["from"] == SENDER and stored["broadcastList"] == LIST
    assert not session.db.chat_exists(LIST)
    assert session.db.unread(SENDER) == 1
    assert [d["response"]["id"]["remote"] for n, d in session.emitted
            if n == "received-message"] == [SENDER]


def test_it_joins_the_conversation_filed_under_the_number(session):
    session.db.chat(SENDER_PN, name="Contact")
    deliver(session)
    assert session.db.unread(SENDER_PN) == 1
    assert not session.db.chat_exists(SENDER)


def test_a_known_number_lid_pair_is_found_without_the_alternative_address(session):
    session.db.chat(SENDER_PN, name="Contact")
    session.existing_chat = lambda jid: SENDER_PN if jid == SENDER else ""
    deliver(session, sender_alt="@s.whatsapp.net")
    assert session.db.unread(SENDER_PN) == 1
    assert not session.db.chat_exists(SENDER)


@pytest.mark.parametrize("filed", [SENDER, SENDER_PN])
def test_read_and_played_confirm_to_the_list_as_the_sending_address(session, filed):
    session.db.chat(filed, name="Contact")
    deliver(session)
    sent = []
    session.client.mark_read = lambda *ids, chat, sender, receipt: sent.append(
        (ids, f"{chat.User}@{chat.Server}", f"{sender.User}@{sender.Server}"))
    assert session.read_and_confirm(filed) == (1, True)
    remote = session.db.wpp_message("LIST1")["id"]["remote"]
    assert session.mark_played(f"false_{remote}_LIST1")
    assert sent == [(("LIST1",), LIST, SENDER)] * 2


def test_a_receipt_on_the_list_finds_the_conversation(session):
    deliver(session)
    assert broadcast_lists.chat_of_receipt(session.db, LIST, ["x", "LIST1"]) == SENDER
    assert broadcast_lists.chat_of_receipt(session.db, LIST, ["x"]) == LIST
    assert broadcast_lists.chat_of_receipt(session.db, SENDER, ["LIST1"]) == SENDER
