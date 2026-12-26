"""Action routes on chats: pure functions, the store (clear, delete,
receipts) and the routes that do not need neonize."""
import asyncio
from types import SimpleNamespace as N

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import chat_actions as ca
from store import Store


def test_keep_starred_by_default():
    assert ca.keep_starred({}) is True
    assert ca.keep_starred({"keepStarred": True}) is True
    assert ca.keep_starred({"keepStarred": False}) is False
    assert ca.keep_starred({"keepStarred": "false"}) is False


def test_phones_accepts_list_or_text():
    assert ca.phones({"phone": ["1@c.us", "2@c.us"]}) == ["1@c.us", "2@c.us"]
    assert ca.phones({"phone": "1@c.us"}) == ["1@c.us"]
    for body in ({}, {"phone": []}, {"phone": [""]}):
        with pytest.raises(ValueError):
            ca.phones(body)


def test_typing_state():
    assert ca.typing_state(0) == ("CHAT_PRESENCE_COMPOSING", "CHAT_PRESENCE_MEDIA_TEXT")
    assert ca.typing_state("1") == ("CHAT_PRESENCE_COMPOSING", "CHAT_PRESENCE_MEDIA_AUDIO")
    assert ca.typing_state(2)[0] == "CHAT_PRESENCE_PAUSED"
    for bad in (3, None, "x"):
        with pytest.raises(ValueError):
            ca.typing_state(bad)


def test_receipt_participants_one_row_per_person():
    rows = [("a@c.us", "delivered", 10), ("a@c.us", "read", 20),
            ("b@c.us", "delivered", 12), ("c@c.us", "played", 30)]
    output = {p["id"]: p for p in ca.receipt_participants(rows)}
    assert output["a@c.us"] == {"id": "a@c.us", "deliveredAt": 10, "readAt": 20}
    assert output["b@c.us"] == {"id": "b@c.us", "deliveredAt": 12}
    # whoever listened also received: without a delivery receipt, delivery takes the same time
    assert output["c@c.us"] == {"id": "c@c.us", "playedAt": 30, "deliveredAt": 30}


def test_receipt_participants_ignores_an_unknown_stage():
    assert ca.receipt_participants([("a@c.us", "sent", 5)]) == []


def msg(mid, starred=False, t=1):
    return {"id": {"id": mid, "fromMe": False}, "fromMe": False, "t": t, "star": starred}


def test_clear_chat_keeps_the_starred_ones(tmp_path):
    db = Store(str(tmp_path / "x.db"))
    db.chat("a@s.whatsapp.net", unread=3)
    db.message("a@s.whatsapp.net", msg("1", starred=True))
    db.message("a@s.whatsapp.net", msg("2"))
    db.message("b@s.whatsapp.net", msg("3"))
    assert db.clear_chat("a@s.whatsapp.net", keep_starred=True) == 1
    assert [m["id"]["id"] for m in db.messages("a@s.whatsapp.net")] == ["1"]
    assert [m["id"]["id"] for m in db.messages("b@s.whatsapp.net")] == ["3"]
    assert db.unread("a@s.whatsapp.net") == 0


def test_clear_chat_without_keeping_deletes_everything_and_releases_the_pinned(tmp_path):
    db = Store(str(tmp_path / "x.db"))
    db.message("a@s.whatsapp.net", msg("1", starred=True))
    db.pin_message("1", "a@s.whatsapp.net", True, ts=1)
    assert db.clear_chat("a@s.whatsapp.net", keep_starred=False) == 1
    assert db.messages("a@s.whatsapp.net") == []
    assert db.pinned_of(["a@s.whatsapp.net"], 2) == []


def test_delete_chat_takes_it_off_the_list(tmp_path):
    db = Store(str(tmp_path / "x.db"))
    db.chat("a@s.whatsapp.net", name="Ana")
    db.message("a@s.whatsapp.net", msg("1", starred=True))
    db.delete_chat("a@s.whatsapp.net")
    assert not db.chat_exists("a@s.whatsapp.net")
    assert db.messages("a@s.whatsapp.net") == []


def test_receipt_keeps_the_first_time_of_each_stage(tmp_path):
    db = Store(str(tmp_path / "x.db"))
    db.receipt("m1", "a@c.us", "delivered", 10)
    db.receipt("m1", "a@c.us", "delivered", 99)
    db.receipt("m1", "a@c.us", "read", 20)
    assert db.receipts_of("m1") == [("a@c.us", "delivered", 10), ("a@c.us", "read", 20)]
    assert db.receipts_of("other") == []


def ask(tmp_path, path, body, prepare=lambda db: None, connected=True):
    db = Store(str(tmp_path / "x.db"))
    prepare(db)
    s = N(db=db, client=object() if connected else None,
          status="CONNECTED" if connected else "CLOSED",
          chat_keys=lambda jid: [], existing_chat=lambda jid: "",
          id_parts=staticmethod(lambda serial: (
              serial.startswith("true_"), "", serial.split("_")[2] if serial.count("_") >= 2 else serial, "")))

    async def in_thread(function, *args):
        return function(*args)

    async def run():
        app = web.Application()
        ca.register_routes(
            app.router, session=lambda req: s, ok=lambda **kw: web.json_response(kw),
            error=lambda m, status=500: web.json_response(
                {"status": "error", "message": str(m)}, status=status),
            in_thread=in_thread)
        async with TestClient(TestServer(app)) as client:
            response = await client.post(path, json=body)
            return response.status, await response.json()
    return asyncio.run(run())


def test_message_ack_returns_the_participants(tmp_path):
    def prepare(db):
        db.receipt("M1", "a@c.us", "delivered", 10)
        db.receipt("M1", "a@c.us", "read", 20)
    status, body = ask(tmp_path, "/api/t/message-ack",
                       {"messageId": "true_55@c.us_M1"}, prepare)
    assert status == 200
    assert body["response"] == {
        "participants": [{"id": "a@c.us", "deliveredAt": 10, "readAt": 20}],
        "deliveryRemaining": 0}


def test_message_ack_without_a_receipt_or_of_a_received_message_is_404(tmp_path):
    status, _ = ask(tmp_path, "/api/t/message-ack", {"messageId": "true_55@c.us_M1"})
    assert status == 404

    def prepare(db):
        db.receipt("M2", "a@c.us", "read", 20)
    status, _ = ask(tmp_path, "/api/t/message-ack", {"messageId": "false_55@c.us_M2"}, prepare)
    assert status == 404


def test_clear_chat_validates_the_body_and_the_connection(tmp_path):
    status, _ = ask(tmp_path, "/api/t/clear-chat", {"isGroup": False})
    assert status == 400
    status, body = ask(tmp_path, "/api/t/clear-chat", {"phone": ["55@c.us"]}, connected=False)
    assert status == 404 and body["status"] == "Disconnected"


def test_clear_chat_answers_in_the_format_the_client_checks(tmp_path, monkeypatch):
    monkeypatch.setattr(ca, "clear_on_phone", lambda s, jid, keep: True)
    status, body = ask(tmp_path, "/api/t/clear-chat",
                       {"phone": ["55@c.us"], "isGroup": False, "keepStarred": False})
    assert status == 200
    assert body["response"] == {"data": {"55@c.us": True}, "keepStarred": False}


def test_clear_chat_refused_by_whatsapp_is_500(tmp_path, monkeypatch):
    monkeypatch.setattr(ca, "clear_on_phone", lambda s, jid, keep: False)
    status, _ = ask(tmp_path, "/api/t/clear-chat", {"phone": ["55@c.us"]})
    assert status == 500


def test_delete_chat_and_the_bulk_routes(tmp_path, monkeypatch):
    deleted = []
    monkeypatch.setattr(ca, "delete_on_phone", lambda s, jid: deleted.append(jid) or True)
    status, body = ask(tmp_path, "/api/t/delete-chat", {"phone": ["55@c.us"]})
    assert status == 200 and body["response"]["data"] == {"55@c.us": True}

    def prepare(db):
        db.chat("a@s.whatsapp.net")
        db.chat("b@s.whatsapp.net")
        db.chat("status@broadcast")
    deleted.clear()
    status, body = ask(tmp_path, "/api/t/delete-all-chats", {}, prepare)
    assert body["response"] == {"total": 2, "done": 2}
    assert sorted(deleted) == ["a@s.whatsapp.net", "b@s.whatsapp.net"]


def test_chat_state_refuses_an_unknown_value(tmp_path):
    status, _ = ask(tmp_path, "/api/t/chat-state", {"phone": "55", "chatstate": 7})
    assert status == 400


GROUP = "120363000000000001@g.us"


def row(mid, t, from_me=False, author="", type_="chat"):
    m = {"id": {"id": mid}, "t": t, "fromMe": from_me, "type": type_}
    if author:
        m["author"] = author
    return m


def test_the_clear_index_ends_in_zero_as_whatsapp_web_sends_it():
    assert ca.clear_index(True) == ("0", "0")
    assert ca.clear_index(False) == ("1", "0")


def test_a_group_notification_without_author_is_never_a_key():
    """The bridge listed only the newest stored item: in a group, often a
    notification with no author, a key the phone refuses (the whole clear
    dropped)."""
    rows = [row("A", 100, author="9@lid"), row("B", 110, from_me=True),
            row("N", 120, type_="gp2")]
    plan = ca.range_plan(rows, GROUP, True)
    assert plan["last"] == 110 and plan["last_system"] == 120
    assert plan["messages"] == [(True, "B", "", 110), (False, "A", "9@lid", 100)]
    assert all(own or participant for own, _mid, participant, _t in plan["messages"])


def test_a_received_group_message_without_author_is_left_out():
    plan = ca.range_plan([row("A", 100), row("B", 100, author="9@lid")], GROUP, True)
    assert plan["messages"] == [(False, "B", "9@lid", 100)] and plan["last"] == 100


def test_own_messages_from_the_newest_received_on_are_listed_by_key():
    rows = [row("old", 50, from_me=True), row("in", 100), row("mine", 130, from_me=True)]
    plan = ca.range_plan(rows, "111@lid", False)
    assert plan["last"] == 130
    assert [m[1] for m in plan["messages"]] == ["mine", "in"]
    assert plan["chat"] == "111@lid"


def test_an_empty_or_system_only_chat_still_has_an_end():
    assert ca.range_plan([], GROUP, True)["last"] > 1_700_000_000
    plan = ca.range_plan([row("N", 120, type_="gp2")], GROUP, True)
    assert plan == {"last": 120, "last_system": 0, "messages": [], "chat": GROUP}


def test_the_listed_keys_are_capped():
    rows = [row(str(i), 1000 + i, from_me=True) for i in range(ca.RANGE_MESSAGES_LIMIT + 5)]
    assert len(ca.range_plan(rows, GROUP, True)["messages"]) == ca.RANGE_MESSAGES_LIMIT


def test_the_range_is_built_from_both_addresses_and_names_the_chat_as_the_index(tmp_path):
    db = Store(str(tmp_path / "bridge.db"))
    try:
        db.messages_in_batch([("55@s.whatsapp.net", row("A", 100)),
                              ("9@lid", row("B", 120, from_me=True))])
        s = N(db=db, chat_keys=lambda jid: ["55@s.whatsapp.net", "9@lid"],
              mutation_jid=lambda jid: "9@lid")
        range_ = ca.chat_range(s, "55@s.whatsapp.net")
        assert range_.lastMessageTimestamp == 120
        assert [(m.key.ID, m.key.remoteJID, m.key.fromMe) for m in range_.messages] == [
            ("B", "9@lid", True), ("A", "9@lid", False)]
    finally:
        db.close()


def test_a_state_notice_names_a_persons_chat_by_its_lid():
    import server
    from neonize.proto.Neonize_pb2 import PatchInfo
    sent = []
    s = N(client=N(send_app_state=sent.append), status="CONNECTED",
          mutation_jid=lambda jid: "9@lid" if jid == "55@s.whatsapp.net" else jid)
    s.send_mutation = lambda *a: server.Session.send_mutation(s, *a)
    assert server.Session.send_state(s, "clearChat", 6, PatchInfo.REGULAR_HIGH, None,
                                     "55@s.whatsapp.net", extra=("0", "0")) is True
    assert list(sent[0].Mutations[0].Index) == ["clearChat", "9@lid", "0", "0"]


def test_a_mutation_goes_out_with_its_whole_index_to_the_regular_collection():
    import server
    from neonize.proto.Neonize_pb2 import PatchInfo
    sent = []
    s = N(client=N(send_app_state=sent.append), status="CONNECTED")
    assert server.Session.send_mutation(s, ["call_log", "7@lid", "C1", "1"], 1,
                                        PatchInfo.REGULAR, None) is True
    assert sent[0].Type == PatchInfo.REGULAR
    assert list(sent[0].Mutations[0].Index) == ["call_log", "7@lid", "C1", "1"]
    assert server.Session.send_mutation(N(client=None, status="CONNECTED"), ["x"], 1,
                                        PatchInfo.REGULAR, None) is False


def test_a_chat_notice_is_summarised_without_ids(caplog):
    import logging
    from neonize.proto.waCommon.WACommon_pb2 import MessageKey
    from neonize.proto.waSyncAction.WAWebProtobufSyncAction_pb2 import (
        SyncActionMessage, SyncActionMessageRange)
    range_ = SyncActionMessageRange(lastMessageTimestamp=1000, lastSystemMessageTimestamp=1005)
    range_.messages.append(SyncActionMessage(
        key=MessageKey(remoteJID="9@lid", fromMe=True, ID="SECRETID"), timestamp=1000))
    range_.messages.append(SyncActionMessage(
        key=MessageKey(remoteJID="9@lid", fromMe=False, ID="OTHERID"), timestamp=999))
    text = ca.notice_summary("deleteChat", "9@lid", 1002, range_, True)
    assert text == ("deleteChat notice: chat=lid accepted=True range_last=1000 last_system=1005 "
                    "keys=2 (own 1) newest_stored=1002")
    assert "SECRETID" not in text and "9@lid" not in text
    assert "newest_stored=none" in ca.notice_summary("clearChat", "1@g.us", 0, range_, False)
    assert "chat=group" in ca.notice_summary("clearChat", "1@g.us", 0, range_, False)

    asked = []
    s = N(chat_keys=lambda jid: ["9@lid", "55@s.whatsapp.net"],
          db=N(messages=lambda keys, n: asked.append(keys) or [{"t": 1002}]))
    with caplog.at_level(logging.INFO, logger="bridge"):
        ca.log_notice(s, "deleteChat", "9@lid", range_, True)
    assert "newest_stored=1002" in caplog.text
    assert asked == [["9@lid", "55@s.whatsapp.net"]]
    caplog.clear()
    ca.log_notice(N(chat_keys=lambda jid: [], db=N(messages=lambda keys, n: 1 / 0)),
                  "deleteChat", "9@lid", range_, True)
    assert "deleteChat notice summary" in caplog.text


def test_a_state_notice_carries_the_time_it_was_made():
    action = N(timestamp=0)
    assert ca.stamp_action(action, 1_700_000_000_123.9) is action
    assert action.timestamp == 1_700_000_000_123
    assert ca.stamp_action(None, 5) is None


def test_a_timestamp_already_set_is_kept():
    action = N(timestamp=42)
    ca.stamp_action(action, 99)
    assert action.timestamp == 42


def test_a_message_never_stored_is_covered_by_the_end_of_the_range():
    """The receiver keeps the chat unless each of its latest messages is listed
    or strictly older than the end (compareMessageRanges): #1185."""
    rows = [row("A", 100, author="9@lid"), row("N", 120, type_="gp2")]
    plan = ca.range_plan(rows, GROUP, True, known_until=500)
    assert plan["last"] == 501 and plan["last_system"] == 0
    assert [m[1] for m in plan["messages"]] == ["A"]
    assert ca.range_plan(rows, GROUP, True, known_until=120) == ca.range_plan(rows, GROUP, True)
    # in the same second as the newest stored one: only its own time tells
    plan = ca.range_plan(rows, GROUP, True, known_until=120, unstored_until=120)
    assert plan["last"] == 121 and plan["last_system"] == 0
    # between the last message and a newer notice, which keeps its own field
    plan = ca.range_plan(rows, GROUP, True, known_until=120, unstored_until=110)
    assert plan["last"] == 111 and plan["last_system"] == 120
    assert ca.range_plan(rows, GROUP, True, known_until=120, unstored_until=99)["last"] == 100
    only_system = ca.range_plan(rows[1:], GROUP, True, known_until=120, unstored_until=110)
    assert only_system["last"] == 120 and only_system["last_system"] == 0


def test_an_undecryptable_message_moves_the_end_of_a_delete_and_not_of_a_read(tmp_path):
    db = Store(str(tmp_path / "bridge.db"))
    try:
        db.message("9@lid", row("A", 100), None)
        db.on_arrival("9@lid", 100, True)
        db.heard_of("9@lid", 300)
        db.heard_of("9@lid", 200)           # out of order: never goes back
        db.heard_of("unknown@lid", 900)     # creates no chat
        assert not db.chat_exists("unknown@lid")
        assert db.known_until(["9@lid", "55@s.whatsapp.net"]) == 300
        assert db.known_until(["unknown@lid"]) == 0
        assert db.unstored_until(["9@lid"]) == 300 and db.unstored_until(["unknown@lid"]) == 0
        s = N(db=db, chat_keys=lambda jid: ["9@lid"], mutation_jid=lambda jid: jid)
        assert ca.chat_range(s, "9@lid", whole=True).lastMessageTimestamp == 301
        assert ca.chat_range(s, "9@lid").lastMessageTimestamp == 100
    finally:
        db.close()


def test_the_read_notice_of_a_group_never_carries_a_notification_as_key(tmp_path):
    """The newest item of a group is often a notice with no author, a key the
    phone refuses and the whole read notice with it."""
    import server
    db = Store(str(tmp_path / "bridge.db"))
    sent = []
    try:
        db.messages_in_batch([(GROUP, row("A", 100, author="9@lid")),
                              (GROUP, row("N", 120, type_="gp2"))])
        s = N(db=db, chat_keys=lambda jid: [jid], mutation_jid=lambda jid: jid,
              client=N(send_app_state=sent.append))
        assert server.Session._send_read_notice(s, GROUP, True) is True
        mutation = sent[0].Mutations[0]
        assert list(mutation.Index) == ["markChatAsRead", GROUP]
        keys = [m.key for m in mutation.Value.markChatAsReadAction.messageRange.messages]
        assert [(k.ID, k.participant) for k in keys] == [("A", "9@lid")]
    finally:
        db.close()
