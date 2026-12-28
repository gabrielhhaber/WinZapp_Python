"""Reporting a contact to WhatsApp.

POST /api/<session>/report-contact {"contactId"} sends WhatsApp Web's report of
a person from the contact information (WAWebReportSpamJob.reportSpam with no
message, read over CDP on 2026-12-26):

  <iq to="s.whatsapp.net" type="set" xmlns="spam">
    <spam_list jid="..." spam_flow="account_info_report">
      <message from="..." t="..." id="..." type="text|media|poll">
        <raw v="2" mediatype="image" local_message_type="23">Message</raw>
      </message> (the last five received, newest first)
    </spam_list>
  </iq>

What is left out is optional in WhatsApp Web's stanza: the trace id of its own
telemetry and the reporting tokens. A deleted message is not sent (there is
nothing left of it here) and a message whose content the bridge does not keep
goes without its <raw>, as WhatsApp Web sends one it could not open.

Blocking is not done here: the app blocks after the report, through the same
route as its menu. The pure functions are at the top (test_report_contact.py).
Not run against a real account: a report cannot be taken back.
"""
import asyncio
import base64
import logging

from aiohttp import web

import msgmap
import raw_queries as rq

log = logging.getLogger("bridge")

MESSAGES = 5
#: How many stored messages to look through for five received ones.
LOOKED_AT = 200

#: WAWebSpamUtils.msgTypeToReportLocalMessageType, for the types that are
#: reported (SPAM_REPORT_SUPPORTED_MESSAGE_TYPES).
LOCAL_TYPES = {
    "audio": 1, "buttons_response": 6, "chat": 8, "document": 13, "event_creation": 15,
    "image": 23, "interactive": 24, "list": 27, "list_response": 28, "location": 29,
    "native_flow": 31, "poll_creation": 42, "poll_result_snapshot": 43, "ptt": 47, "ptv": 48,
    "sticker": 56, "sticker-pack": 57, "vcard": 60, "video": 61}
#: The media types of WAWebBackendJobs.flow by the type of the message.
MEDIA_TYPES = {"audio": "audio", "document": "document", "image": "image", "location": "location",
               "ptt": "ptt", "ptv": "ptv", "sticker": "sticker", "sticker-pack": "sticker_pack",
               "vcard": "vcard", "video": "video"}


def reportable(messages) -> list:
    """The last MESSAGES received ones that can be reported, newest first."""
    received = [m for m in messages if not m["id"].get("fromMe") and m.get("type") in LOCAL_TYPES]
    return received[::-1][:MESSAGES]


def content_of(message, record):
    """The serialized Message to show WhatsApp, without the message's secret;
    None when the bridge keeps no more than its description."""
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message
    if record:
        content = Message.FromString(record)
        if content.HasField("messageContextInfo"):
            content.messageContextInfo.ClearField("messageSecret")
        return content.SerializeToString()
    if message["type"] == "chat" and message.get("body"):
        return Message(conversation=message["body"]).SerializeToString()
    return None


def message_node(message, sender, content) -> dict:
    kind = message["type"]
    media = MEDIA_TYPES.get(kind)
    nodes = []
    if content is not None:
        raw = {"v": "2", "local_message_type": str(LOCAL_TYPES[kind])}
        if media:
            raw["mediatype"] = media
        nodes.append(rq.node("raw", raw, {"bytes": base64.b64encode(content).decode()}))
    if kind.startswith("poll"):
        nodes.append(rq.node("meta", {"polltype": "creation", "contenttype": "text"}))
    return rq.node("message", {
        "from": rq.jid(sender), "id": message["id"]["id"], "t": str(int(message["t"])),
        "type": "poll" if kind.startswith("poll") else "media" if media else "text"}, nodes)


def report_query(contact, nodes) -> dict:
    return {"namespace": "spam", "type": "set", "content": [rq.node("spam_list", {
        "jid": rq.jid(contact), "spam_flow": "account_info_report"}, nodes)]}


def send_report(s, contact):
    """Raises raw_queries.QueryError when WhatsApp refuses. Runs on a thread."""
    keys = s.chat_keys(contact) or [contact]
    if not contact.endswith("@lid"):        # a chat's address in WhatsApp Web, when known
        contact = s._other_address(contact) or contact
    chosen = reportable(s.db.messages(keys, LOOKED_AT))
    nodes = [message_node(m, contact, content_of(m, s.db.media_record(m["id"]["id"])))
             for m in chosen]
    rq.send_iq(s.client, report_query(contact, nodes))


def register_routes(r, *, session, ok):
    async def report_contact(req):
        s = session(req)
        try:
            body = await req.json()
        except ValueError:
            body = None
        body = body if isinstance(body, dict) else {}
        contact = msgmap.jid_whatsmeow(str(body.get("contactId") or ""))
        user, _, server = contact.partition("@")
        if not user.isdigit() or server not in ("s.whatsapp.net", "lid"):
            return web.json_response({"status": "error", "code": "invalid_contact"}, status=400)
        if s.status != "CONNECTED" or not rq.available(s.client):
            return web.json_response({"status": "error", "code": "unavailable"}, status=503)
        try:
            await asyncio.get_running_loop().run_in_executor(None, send_report, s, contact)
        except Exception as error:
            log.warning("report-contact failed (%s %s)", type(error).__name__,
                        getattr(error, "code", ""))
            if isinstance(error, rq.QueryError) and not error.code:
                # No answer from WhatsApp: it may have taken the report.
                return web.json_response({"status": "error", "code": "report_unconfirmed"}, status=504)
            return web.json_response({"status": "error", "code": "report_failed"}, status=502)
        return ok(status="success", response={"reported": True})

    r.add_post("/api/{tok}/report-contact", report_contact)
