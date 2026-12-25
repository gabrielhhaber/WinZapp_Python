"""Scheduled messages on the Neonize engine (scheduled_messages.py)."""
import asyncio
import base64
import json
import time
from types import SimpleNamespace as N

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import ImageMessage, Message

import scheduled_messages as sm
from store import Store

CHAT = "5511999990000@s.whatsapp.net"


def test_the_window_is_whatsapp_webs():
    now = 1_800_000_000
    assert sm.window_error(now + 599, now) and sm.window_error(now + sm.MAX_SECONDS + 1, now)
    assert not sm.window_error(now + 600, now) and not sm.window_error(now + sm.MAX_SECONDS, now)
    assert sm.window_error("soon", now) and sm.window_error(True, now)


def test_the_wrapper_hides_the_text_behind_the_reveal_key():
    message, key = sm.wrapper("oi", "rk-1", secret=b"s" * 32)
    reveal = message.conditionalRevealMessage
    assert reveal.revealKeyID == "rk-1" and len(key) == 32 and len(reveal.encIV) == 12
    assert b"oi" not in message.SerializeToString()
    assert message.messageContextInfo.messageSecret == b"s" * 32
    inner = Message.FromString(sm.decrypt(key, reveal.encIV, reveal.encPayload))
    assert inner.conversation == "oi" and inner.messageContextInfo.messageSecret == b"s" * 32


def test_the_stanza_nodes_carry_the_key_and_the_time():
    nodes = sm.schedule_nodes("rk", b"\x01\x02", 1234)
    meta = nodes[0]
    assert meta["attrs"] == {"type": "scheduled_message", "st": "1234"}
    key = meta["content"][0]
    assert key["attrs"] == {"rkid": "rk"}
    assert base64.b64decode(key["content"]["bytes"]) == b"\x01\x02"
    assert sm.unschedule_nodes("rk") == [{"tag": "meta", "attrs": {"type": "scheduled_message"}, "content": [
        {"tag": "key", "attrs": {"rkid": "rk"}}]}]


def test_unscheduling_is_a_protocol_message_about_the_original():
    message = sm.unschedule_message(CHAT, "ID1")
    assert message.protocolMessage.type == 32
    assert (message.protocolMessage.key.ID, message.protocolMessage.key.fromMe) == ("ID1", True)


def test_the_post_notification_says_whether_it_worked():
    assert sm.post_result('{"rkid": "a", "status": "SUCCESS"}') == ("a", True)
    assert sm.post_result('{"rkid": "a", "status": "FAILED"}') == ("a", False)
    assert sm.post_result('{"rkid": "a", "error_code": 5}') == ("a", False)
    assert sm.post_result("nonsense") == ("", False)


def _session(tmp_path, sent=None):
    db = Store(str(tmp_path / "b.db"))
    emitted = []
    calls = []

    class Client:
        def send_raw_message(self, request):
            calls.append(request)
            return {"id": f"M{len(calls)}"} if sent is None else sent

    s = N(db=db, client=Client(), status="CONNECTED", me="5511888880000@s.whatsapp.net",
          name="acct", emit=lambda e, d: emitted.append((e, d)),
          id_parts=lambda serial: (True, "", serial.split("_")[-1], ""))
    return s, emitted, calls


def _app(s):
    app = web.Application()

    async def in_thread(fn):
        return fn()
    sm.register_routes(app.router, session=lambda req: s, ok=lambda **kw: web.json_response(kw),
                       destination_of=lambda p: p, in_thread=in_thread)
    return app


def _run(s, steps):
    async def go():
        async with TestClient(TestServer(_app(s))) as client:
            async def post(route, body):
                answer = await client.post(f"/api/t/{route}", json=body)
                return answer.status, await answer.json()
            return await steps(post)
    return asyncio.run(go())


def test_schedule_list_unschedule_and_the_reveal(monkeypatch, tmp_path):
    monkeypatch.setattr(sm, "can_send", lambda c: True)
    s, emitted, calls = _session(tmp_path)
    due = int(time.time()) + 3600

    async def steps(post):
        done = await post("schedule-message", {"phone": CHAT, "message": "oi", "scheduledTime": due})
        listed = await post("scheduled-messages", {"phone": CHAT})
        gone = await post("unschedule-message", {"phone": CHAT, "messageId": listed[1]["response"][0]["id"]})
        after = await post("scheduled-messages", {"phone": CHAT})
        return done, listed, gone, after
    done, listed, gone, after = _run(s, steps)
    assert done[0] == 200 and done[1]["response"]["id"].endswith("_M1")
    assert listed[1]["response"] == [{"id": done[1]["response"]["id"], "text": "oi",
                                      "kind": "text", "scheduledTime": due, "status": "pending"}]
    assert gone[0] == 200 and after[1]["response"] == []
    assert calls[0]["nodes"][0]["attrs"]["st"] == str(due)
    assert calls[1]["nodes"][0]["tag"] == "meta" and "st" not in calls[1]["nodes"][0]["attrs"]
    assert emitted == []          # nothing reaches the chat before the server reveals it


def test_a_post_notification_puts_the_text_in_the_chat(monkeypatch, tmp_path):
    monkeypatch.setattr(sm, "can_send", lambda c: True)
    s, emitted, _ = _session(tmp_path)
    due = int(time.time()) + 3600
    s.db.scheduled_put("rk", CHAT, "M1", "oi", due)
    event = N(Payload=json.dumps({"chat_jid": CHAT, "rkid": "rk", "status": "SUCCESS"}))
    assert sm.notified(s, "scheduled_message_post", event) is True
    assert emitted and emitted[0][0] == "received-message"
    assert emitted[0][1]["response"]["body"] == "oi" and emitted[0][1]["response"]["fromMe"]
    assert s.db.scheduled_list(CHAT) == []
    assert sm.notified(s, "scheduled_message_post", event) is True and len(emitted) == 1
    assert sm.notified(s, "on_state_change", event) is False


def test_a_refused_post_marks_the_record_failed(tmp_path):
    s, emitted, _ = _session(tmp_path)
    s.db.scheduled_put("rk", CHAT, "M1", "oi", 5)
    sm.notified(s, "scheduled_message_post", N(Payload='{"rkid": "rk", "error_code": 419}'))
    assert emitted == [] and s.db.scheduled_get(rkid="rk")["status"] == "failed"


def test_the_routes_refuse_what_whatsapp_refuses(monkeypatch, tmp_path):
    monkeypatch.setattr(sm, "can_send", lambda c: True)
    s, _, calls = _session(tmp_path)
    due = int(time.time()) + 3600
    for i in range(sm.MAX_PER_CHAT):
        s.db.scheduled_put(f"rk{i}", CHAT, f"M{i}", "x", due)

    async def steps(post):
        return [
            await post("schedule-message", {"phone": CHAT, "message": "oi", "scheduledTime": due}),
            await post("schedule-message", {"phone": CHAT, "message": "oi", "scheduledTime": 5}),
            await post("schedule-message", {"phone": CHAT, "message": " ", "scheduledTime": due}),
            await post("schedule-message", {"phone": "1@newsletter", "message": "oi", "scheduledTime": due}),
            await post("unschedule-message", {"phone": CHAT, "messageId": "true_x_NOPE"}),
        ]
    got = _run(s, steps)
    assert [(a, b["code"]) for a, b in got] == [
        (400, "schedule_limit"), (400, "schedule_out_of_window"), (400, "schedule_invalid"),
        (503, "schedule_unavailable"), (404, "schedule_not_found")]
    assert calls == []


def test_a_build_without_raw_messages_says_unavailable(monkeypatch, tmp_path):
    monkeypatch.setattr(sm, "can_send", lambda c: False)
    s, _, _ = _session(tmp_path)

    async def steps(post):
        return await post("schedule-message", {"phone": CHAT, "message": "oi",
                                                "scheduledTime": int(time.time()) + 3600})
    status, body = _run(s, steps)
    assert (status, body["code"]) == (503, "schedule_unavailable")


def test_a_record_whose_notification_was_never_seen_expires(monkeypatch, tmp_path):
    monkeypatch.setattr(sm, "can_send", lambda c: True)
    s, _, _ = _session(tmp_path)
    now = int(time.time())
    s.db.scheduled_put("old", CHAT, "M0", "x", now - sm.EXPIRE_GRACE - 60)
    s.db.scheduled_put("new", CHAT, "M1", "y", now + 3600)

    async def steps(post):
        return await post("scheduled-messages", {"phone": CHAT})
    status, body = _run(s, steps)
    assert [row["text"] for row in body["response"]] == ["y"]
    assert s.db.scheduled_get(rkid="old")["status"] == "expired"


def _media_session(tmp_path):
    s, emitted, calls = _session(tmp_path)
    built = []

    def build_image_message(path, caption=None):
        built.append((open(path, "rb").read(), caption))
        return Message(imageMessage=ImageMessage(caption=caption, mimetype="image/jpeg",
                                                 directPath="/v/x", mediaKey=b"k" * 32))
    s.client.build_image_message = build_image_message
    return s, emitted, calls, built


def test_a_photo_is_uploaded_wrapped_listed_and_revealed(monkeypatch, tmp_path):
    monkeypatch.setattr(sm, "can_send", lambda c: True)
    s, emitted, calls, built = _media_session(tmp_path)
    due = int(time.time()) + 3600
    body = {"phone": CHAT, "message": "legenda", "scheduledTime": due, "type": "image",
            "base64": base64.b64encode(b"\xff\xd8jpeg").decode()}

    async def steps(post):
        return (await post("schedule-message", body), await post("scheduled-messages", {"phone": CHAT}))
    done, listed = _run(s, steps)
    assert done[0] == 200 and built == [(b"\xff\xd8jpeg", "legenda")]
    assert listed[1]["response"][0]["kind"] == "image" and listed[1]["response"][0]["text"] == "legenda"
    # the wire message is the wrapper: the photo's keys are only inside the ciphertext
    wire = Message.FromString(__import__("base64").b64decode(calls[0]["message"]))
    assert not wire.HasField("imageMessage") and b"/v/x" not in wire.SerializeToString()
    row = s.db.scheduled_list(CHAT)[0]
    event = N(Payload=json.dumps({"chat_jid": CHAT, "rkid": row["rkid"], "status": "SUCCESS"}))
    assert sm.notified(s, "scheduled_message_post", event) is True
    shown = emitted[0][1]["response"]
    assert shown["type"] == "image" and shown["caption"] == "legenda" and shown["fromMe"]


def test_a_photo_without_caption_is_fine_and_other_media_is_not(monkeypatch, tmp_path):
    monkeypatch.setattr(sm, "can_send", lambda c: True)
    s, _, calls, built = _media_session(tmp_path)
    due = int(time.time()) + 3600
    good = base64.b64encode(b"x").decode()

    async def steps(post):
        return [
            await post("schedule-message", {"phone": CHAT, "scheduledTime": due, "type": "image", "base64": good}),
            await post("schedule-message", {"phone": CHAT, "scheduledTime": due, "type": "audio", "base64": good}),
            await post("schedule-message", {"phone": CHAT, "scheduledTime": due, "type": "image", "base64": "@@"}),
        ]
    got = _run(s, steps)
    assert [a for a, _ in got] == [200, 400, 400]
    assert built == [(b"x", None)] and len(calls) == 1


def test_media_fields_reads_a_text_as_none():
    assert sm.media_fields({"message": "oi"}) is None
    assert sm.media_fields({"type": "video", "base64": "AAAA", "message": "c"}) == ("video", b"\x00\x00\x00", "c")


def test_the_typed_post_event_reaches_the_same_path(monkeypatch, tmp_path):
    """neonize 0.15.0 types the post notification, so it no longer arrives as a
    NewsletterChange: its own handler must put the text in the chat."""
    monkeypatch.setattr(sm, "can_send", lambda c: True)
    s, emitted, _ = _session(tmp_path)
    handlers = {}

    class Client:
        def event(self, cls):
            def register(fn):
                handlers[cls.__name__] = fn
                return fn
            return register

    import neonize.events as nev
    if not hasattr(nev, "ScheduledMessagePostEv"):
        class ScheduledMessagePostEv:        # an older neonize: the build under test has it
            pass
        monkeypatch.setattr(nev, "ScheduledMessagePostEv", ScheduledMessagePostEv, raising=False)
    sm.register_events(Client(), s)
    due = int(time.time()) + 3600
    s.db.scheduled_put("rk", CHAT, "M1", "oi", due)
    handlers["ScheduledMessagePostEv"](None, N(RevealKeyID="rk", Status="SUCCESS"))
    assert emitted and emitted[0][1]["response"]["body"] == "oi"
    assert s.db.scheduled_list(CHAT) == []


def test_a_typed_post_event_with_a_failed_status_marks_the_record_failed(tmp_path):
    s, emitted, _ = _session(tmp_path)
    s.db.scheduled_put("rk", CHAT, "M1", "oi", 5)
    sm.notified(s, "scheduled_message_post", N(Payload=sm.typed_payload(N(RevealKeyID="rk", Status="FAILED"))))
    assert emitted == [] and s.db.scheduled_get(rkid="rk")["status"] == "failed"
