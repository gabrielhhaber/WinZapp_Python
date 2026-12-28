"""The advanced chat privacy on the Neonize engine (advanced_privacy.py)."""
import pytest
from neonize.proto.waCommon.WACommon_pb2 import ACP2Setting, LimitSharing
from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import (
    FutureProofMessage, Message, MessageContextInfo, ProtocolMessage)
from neonize.proto.waHistorySync.WAWebProtobufsHistorySync_pb2 import Conversation

import advanced_privacy as ap
from store import Store

SENT = 1_800_000_000
MS = SENT * 1000


def setting(on, when=MS):
    return LimitSharing(sharingLimited=on, limitSharingSettingTimestamp=when)


def restricted(on, when=MS):
    return ACP2Setting(enabled=on, settingTimestamp=when)


def notice(on, when=MS):
    return Message(protocolMessage=ProtocolMessage(
        type=ProtocolMessage.LIMIT_SHARING, limitSharing=setting(on, when)))


def test_the_notice_of_a_change_says_on_and_off():
    assert ap.in_message(notice(True), SENT) == (True, MS)
    assert ap.in_message(notice(False), SENT) == (False, MS)
    wrapped = Message(limitSharingMessage=FutureProofMessage(message=notice(True)))
    assert ap.in_message(wrapped, SENT) == (True, MS)


def test_an_ordinary_message_carries_the_setting():
    message = Message(conversation="hi", messageContextInfo=MessageContextInfo(limitSharingV2=setting(True)))
    assert ap.in_message(message, SENT) == (True, MS)


def test_the_restricted_chat_setting_that_replaces_it_counts_too():
    told = Message(protocolMessage=ProtocolMessage(
        type=ProtocolMessage.ACP2_SETTING, acp2Setting=restricted(True)))
    assert ap.in_message(told, SENT) == (True, MS)
    assert ap.in_message(Message(acp2SettingMessage=FutureProofMessage(message=told)), SENT) == (True, MS)
    carried = Message(conversation="hi", messageContextInfo=MessageContextInfo(
        limitSharingV2=setting(False, MS - 5), acp2Setting=restricted(True)))
    assert ap.in_message(carried, SENT) == (True, MS)
    assert ap.in_history(Conversation(ID="1@lid", acp2Setting=restricted(True))) == (True, MS)


@pytest.mark.parametrize("message", [
    None, Message(conversation="hi"), Message(protocolMessage=ProtocolMessage(type=0)),
    notice(True, 0), notice(True, (SENT + 61) * 1000),
    Message(protocolMessage=ProtocolMessage(limitSharing=LimitSharing(limitSharingSettingTimestamp=MS)))])
def test_what_says_nothing(message):
    """No setting, no date, or a date after the message that brought it."""
    assert ap.in_message(message, SENT) is None


def test_the_history_says_it_only_with_a_date():
    assert ap.in_history(Conversation(ID="1@lid", limitSharing=True, limitSharingSettingTimestamp=7)) == (True, 7)
    assert ap.in_history(Conversation(ID="1@lid", limitSharing=True)) is None


def group(*children):
    return {"tag": "iq", "content": [{"tag": "group", "content": [{"tag": t} for t in children]}]}


def test_a_group_says_it_with_a_node_that_is_only_there_while_on():
    assert ap.in_group(group("participant", "limit_sharing_enabled")) is True
    assert ap.in_group(group("limit_companion_sharing_enabled")) is True
    assert ap.in_group(group("participant")) is False
    assert ap.in_group({"tag": "iq"}) is None


class _Session(ap.AdvancedPrivacy):
    def __init__(self, db, keys):
        self.db, self.keys, self.asked = db, keys, 0

    def chat_keys(self, _jid):
        self.asked += 1
        return self.keys


@pytest.fixture
def db(tmp_path):
    store = Store(str(tmp_path / "bridge.db"))
    yield store
    store.close()


def test_the_newest_setting_stays_whatever_the_order(db):
    for jid in ("55@s.whatsapp.net", "77@lid"):
        db.chat(jid)
    s = _Session(db, ["77@lid", "55@s.whatsapp.net"])
    assert s.chat_privacy("77@lid") is None         # unknown, not off
    s.observe_privacy("77@lid", notice(True), SENT)
    s.observe_privacy("77@lid", notice(False, MS - 1), SENT)
    s.history_privacy([("77@lid", Conversation(ID="77@lid", limitSharing=False, limitSharingSettingTimestamp=3))])
    assert s.chat_privacy("55@s.whatsapp.net") is True
    assert db.chat_privacy("55@s.whatsapp.net") == (True, MS)
    s.observe_privacy("77@lid", notice(False, MS + 1), SENT)
    assert s.chat_privacy("77@lid") is False


def test_a_repeated_setting_asks_neonize_nothing(db):
    """Every message of such a chat carries it."""
    db.chat("77@lid")
    s = _Session(db, ["77@lid"])
    for _ in range(3):
        s.observe_privacy("77@lid", notice(True), SENT)
    assert s.asked == 1


def test_a_notice_lists_no_empty_chat_and_a_group_is_left_out(db):
    s = _Session(db, [])
    s.observe_privacy("9@lid", notice(True), SENT)
    assert not db.chat_exists("9@lid")
    db.chat("9@lid")
    s.observe_privacy("9@lid", notice(True), SENT)
    assert db.chat_privacy("9@lid") == (True, MS)
    db.chat("1-2@g.us")
    s.observe_privacy("1-2@g.us", notice(True), SENT)
    assert db.chat_privacy("1-2@g.us") is None
