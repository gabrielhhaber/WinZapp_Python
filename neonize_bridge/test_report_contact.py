"""Reporting a contact on the Neonize engine (report_contact.py)."""
import asyncio
import base64
from types import SimpleNamespace as N

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import ImageMessage, Message, MessageContextInfo

import report_contact as rc
import raw_queries as rq

WHO = "777@lid"


def message(id_, kind="chat", from_me=False, body="hi", t=5):
    return {"id": {"id": id_, "fromMe": from_me}, "type": kind, "body": body, "t": t}


def test_the_last_five_received_go_newest_first():
    chat = [message(f"M{i}") for i in range(7)]
    chat += [message("MINE", from_me=True), message("GONE", "revoked"), message("NOTICE", "gp2")]
    assert [m["id"]["id"] for m in rc.reportable(chat)] == ["M6", "M5", "M4", "M3", "M2"]


def test_the_content_goes_without_the_message_s_secret():
    record = Message(imageMessage=ImageMessage(caption="x"),
                     messageContextInfo=MessageContextInfo(messageSecret=b"s" * 32)).SerializeToString()
    sent = Message.FromString(rc.content_of(message("A", "image"), record))
    assert sent.imageMessage.caption == "x" and not sent.messageContextInfo.HasField("messageSecret")
    assert Message.FromString(rc.content_of(message("A"), None)).conversation == "hi"
    assert rc.content_of(message("A", "location"), None) is None


def test_the_stanza_of_a_message():
    node = rc.message_node(message("A", "image"), WHO, b"\x01")
    assert node["attrs"] == {"from": {"jid": WHO}, "id": "A", "t": "5", "type": "media"}
    (raw,) = node["content"]
    assert raw == {"tag": "raw", "attrs": {"v": "2", "local_message_type": "23", "mediatype": "image"},
                   "content": {"bytes": base64.b64encode(b"\x01").decode()}}
    poll = rc.message_node(message("A", "poll_creation"), WHO, None)
    assert poll["attrs"]["type"] == "poll" and [c["tag"] for c in poll["content"]] == ["meta"]
    assert rc.message_node(message("A"), WHO, b"")["attrs"]["type"] == "text"


class Client:
    def __init__(self, answer):
        self.answer, self.sent = answer, []

    def send_iq(self, query):
        self.sent.append(query)
        return self.answer


def test_the_route_reports_and_tells_a_refusal(monkeypatch):
    monkeypatch.setattr(rq, "available", lambda client: True)
    asked = []

    class Db:
        def messages(self, keys, quantity):
            asked.append(keys)
            return [message("A")]

        def media_record(self, _id):
            return None

    s = N(client=Client({"node": {"tag": "iq"}}), status="CONNECTED", db=Db(),
          chat_keys=lambda jid: [jid, "55@s.whatsapp.net"], _other_address=lambda jid: WHO)

    async def run():
        app = web.Application()
        rc.register_routes(app.router, session=lambda req: s, ok=lambda **kw: web.json_response(kw))
        async with TestClient(TestServer(app)) as http:
            async def post(body):
                answer = await http.post("/api/t/report-contact", json=body)
                return answer.status, await answer.json()
            assert await post({"contactId": WHO}) == (200, {"status": "success", "response": {"reported": True}})
            (query,) = s.client.sent
            assert (query["namespace"], query["type"]) == ("spam", "set")
            (spam_list,) = query["content"]
            assert spam_list["attrs"] == {"jid": {"jid": WHO}, "spam_flow": "account_info_report"}
            assert [m["attrs"]["id"] for m in spam_list["content"]] == ["A"]
            assert asked == [[WHO, "55@s.whatsapp.net"]]
            assert (await post({"contactId": "55@c.us"}))[0] == 200     # reported by its @lid
            (spam_list,) = s.client.sent.pop()["content"]
            assert spam_list["attrs"]["jid"] == {"jid": WHO}
            for wrong in ({}, {"contactId": "1-2@g.us"}, {"contactId": "x@lid"}, []):
                assert (await post(wrong))[0] == 400
            assert len(s.client.sent) == 1
            s.client.answer = {"error": "refused", "code": 429}
            assert await post({"contactId": WHO}) == (502, {"status": "error", "code": "report_failed"})
            s.client.answer = {"error": "info query timed out"}      # WhatsApp may have taken it
            assert await post({"contactId": WHO}) == (504, {"status": "error", "code": "report_unconfirmed"})
            s.status = "DISCONNECTED"
            assert (await post({"contactId": WHO}))[0] == 503
    asyncio.run(run())
