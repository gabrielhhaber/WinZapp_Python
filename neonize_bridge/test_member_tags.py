"""The member tags of a group on the Neonize engine (member_tags.py)."""
import asyncio
import base64
from types import SimpleNamespace as N

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message, ProtocolMessage
from neonize.proto.waHistorySync.WAWebProtobufsHistorySync_pb2 import Conversation

import group_events
import member_tags as mt
from store import Store

GROUP = "120363000000000001@g.us"
PHONES = {"1@lid": "551@s.whatsapp.net", "9@lid": "559@s.whatsapp.net"}
LIDS = {phone: lid for lid, phone in PHONES.items()}


def notice(tag, when=100, kind=mt.LABEL_CHANGE):
    message = Message()
    message.protocolMessage.type = kind
    message.protocolMessage.memberLabel.label = tag
    message.protocolMessage.memberLabel.labelTimestamp = when
    return message


def jid(text):
    user, _, server = text.partition("@")
    return N(User=user, Server=server, Device=0)


class Session(mt.MemberTags):
    def __init__(self, path):
        self.db = Store(str(path / "bridge.db"))
        self.me, self.lid = "559:4@s.whatsapp.net", "9@lid"
        self.name, self.status, self.client = "s", "CONNECTED", None

    def _other_address(self, who):
        return PHONES.get(who) or LIDS.get(who) or ""


@pytest.fixture
def s(tmp_path):
    return Session(tmp_path)


def tags(s):
    return {t["id"]: t["tag"] for t in s.member_tags(GROUP)["tags"]}


@pytest.mark.parametrize("text, valid", [
    ("", True), ("Ok", True), ("a" * 30, True), ("Professora de João", True), ("Prédio 3, bloco B!", True),
    ("معلمة", True), ("x", False), ("a" * 31, False), ("   ", False), ("a@b", False), ("50%", False),
    ("a/b", False), ("a^b", False), ("hi\U0001F600", False), ("a\nb", False), ("Joa\u0303o", False), ("\U00020000\U00020000", False), ("a\u202eb", False)])
def test_which_texts_whatsapp_takes(text, valid):
    assert mt.valid_tag(text) is valid


def test_the_change_a_member_sends():
    assert mt.LABEL_CHANGE == ProtocolMessage.GROUP_MEMBER_LABEL_CHANGE
    assert mt.change_in(notice("Teacher")) == ("Teacher", 100)
    assert mt.change_in(notice("")) == ("", 100)
    wrapped = Message()
    wrapped.ephemeralMessage.message.CopyFrom(notice("Teacher"))
    assert mt.change_in(wrapped) == ("Teacher", 100)
    for other in (None, Message(conversation="hi"), notice("Teacher", 0), notice("a@b"), notice("Teacher", kind=0)):
        assert mt.change_in(other) is None


def test_the_newest_change_wins_in_any_order(s):
    assert s.observe_tag(GROUP, "551:3@s.whatsapp.net", notice("Teacher", 200)) is True
    s.observe_tag(GROUP, "1@lid", notice("Student", 100))
    assert s.member_tags(GROUP) == {"mine": "", "tags": [{"id": "1@lid", "phone": "551@c.us", "tag": "Teacher"}]}
    s.observe_tag(GROUP, "1@lid", notice("", 300))
    s.observe_tag(GROUP, "1@lid", notice("Teacher", 200))       # a late one does not bring it back
    assert tags(s) == {}


def test_what_is_no_change_is_left_to_the_chat(s):
    assert s.observe_tag(GROUP, "1@lid", Message(conversation="hi")) is False
    assert s.observe_tag("1@lid", "1@lid", notice("Teacher")) is False
    assert tags(s) == {}


def test_the_history_brings_the_tags_of_groups(s):
    group = Conversation(ID=GROUP)
    for who, tag, when in (("551@s.whatsapp.net", "Teacher", 5), ("2@lid", "", 5), ("9@lid", "Me", 7)):
        person = group.participant.add(userJID=who)
        person.memberLabel.label, person.memberLabel.labelTimestamp = tag, when
    group.participant.add(userJID="3@lid")
    s.observe_tag(GROUP, "9@lid", notice("Newer", 8))
    s.history_tags([(GROUP, group), ("1@lid", group)])
    assert s.member_tags(GROUP)["mine"] == "Newer"
    assert tags(s) == {"1@lid": "Teacher", "9@lid": "Newer"}


def test_a_member_kept_by_number_and_by_lid_is_one_person():
    rows = [("551@s.whatsapp.net", "Old", 1), ("1@lid", "New", 2), ("7@s.whatsapp.net", "Alone", 1)]
    body = mt.answer_body(rows, {"7@s.whatsapp.net"}, lambda who: PHONES.get(who) or LIDS.get(who) or "")
    assert body == {"mine": "Alone", "tags": [{"id": "1@lid", "phone": "551@c.us", "tag": "New"},
                                              {"id": "7@c.us", "phone": "7@c.us", "tag": "Alone"}]}


def test_who_leaves_loses_the_tag_and_all_go_with_this_account(s, monkeypatch):
    s.db.set_member_tags([(GROUP, "1@lid", "A", 1), (GROUP, "9@lid", "B", 1), ("5@g.us", "1@lid", "C", 1)])
    s.roster_changed = lambda e: None
    monkeypatch.setattr(group_events, "event_updates", lambda *a: [])
    left = N(JID=jid(GROUP), Leave=[jid("551@s.whatsapp.net")])
    group_events.group_changed(None, s, left)
    assert tags(s) == {"9@lid": "B"}
    group_events.group_changed(None, s, N(JID=jid(GROUP), Leave=[]))
    assert tags(s) == {"9@lid": "B"}
    group_events.group_changed(None, s, N(JID=jid(GROUP), Leave=[jid("9@lid")]))
    assert s.db.member_tags(GROUP) == [] and s.db.member_tags("5@g.us")


@pytest.mark.parametrize("kept, gone", [("551@s.whatsapp.net", "1@lid"), ("1@lid", "551@s.whatsapp.net")])
def test_who_leaves_loses_the_tag_kept_under_the_other_address(s, kept, gone):
    s.db.set_member_tags([(GROUP, kept, "A", 1)])
    s.tags_after_leaving(N(JID=jid(GROUP), Leave=[jid(gone)]))
    assert s.db.member_tags(GROUP) == []


def test_a_change_is_never_older_than_the_one_it_replaces():
    own = {"9@lid", "559@s.whatsapp.net"}
    assert mt.change_time([], own, 900.7) == 900
    assert mt.change_time([("9@lid", "A", 1000), ("559@s.whatsapp.net", "B", 1200), ("1@lid", "C", 5000)], own, 900) == 1201
    assert mt.change_time([("9@lid", "A", 100)], own, 900) == 900


@pytest.mark.parametrize("tag, reason", [("Teacher", "user_update"), ("", "user_delete")])
def test_the_request_of_ones_own_change(tag, reason):
    request = mt.change_request(GROUP, tag, 100)
    assert request["to"] == GROUP
    assert request["nodes"] == [{"tag": "meta", "attrs": {"appdata": "member_tag", "tag_reason": reason}}]
    sent = Message.FromString(base64.b64decode(request["message"]))
    assert mt.change_in(sent) == (tag, 100)


@pytest.mark.parametrize("text, code", [
    ("you're not participating in that group", "not_in_group"), ("server returned error 403", "not_in_group"),
    ("server returned error 479", "refused"), ("timed out waiting for message send response", "unconfirmed"),
    ("context deadline exceeded", "unconfirmed"), ("websocket not connected", "refused"),
    ("websocket disconnected before message send returned response", "unconfirmed")])
def test_why_the_send_failed(text, code):
    assert mt.failure_code(text) == code
    assert code in mt.STATUS


def test_the_routes(s, monkeypatch):
    sent = []
    answers = [{"id": "X"}, {"error": "server returned error 403"}]
    s.client = N(send_raw_message=lambda request: sent.append(request) or answers.pop(0))
    monkeypatch.setattr(mt.rq, "build_has", lambda client, *_: client is not None)

    async def run():
        app = web.Application()
        mt.register_routes(app.router, session=lambda req: s, ok=lambda **kw: web.json_response(kw))
        async with TestClient(TestServer(app)) as http:
            async def post(body, group=GROUP):
                answer = await http.post(f"/api/t/member-tags/{group}/mine", json=body)
                return answer.status, (await answer.json()).get("code")
            for body in ({}, {"tag": 3}, {"tag": "x"}, []):
                assert await post(body) == (400, "invalid_tag")
            assert await post({"tag": "Ok"}, "1@c.us") == (400, "invalid_group")
            assert sent == []
            # Changed on a phone whose clock is ahead of this computer's.
            s.db.set_member_tags([(GROUP, "9@lid", "FromPhone", 2 ** 32)])
            assert await post({"tag": " Teacher "}) == (200, None)
            assert await post({"tag": "Other"}) == (403, "not_in_group")
            answer = await (await http.get(f"/api/t/member-tags/{GROUP}")).json()
            assert answer == {"status": "success", "response": {
                "mine": "Teacher", "tags": [{"id": "9@lid", "phone": "559@c.us", "tag": "Teacher"}]}}
            s.client = None
            assert await post({"tag": "Ok"}) == (503, "unavailable")
    asyncio.run(run())
