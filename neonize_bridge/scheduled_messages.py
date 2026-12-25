"""Scheduled messages on the Neonize engine: the routes the WPPConnect server
answers (client/api_patches controller/scheduleController.ts, read by
client/core/scheduled_messages.py) — schedule-message, scheduled-messages and
unschedule-message.

How WhatsApp does it (read from WhatsApp Web's own modules over CDP on
2026-12-06; WAWebScheduledMsgCrypto / SenderJob / StanzaContributor):

* The sender encrypts the real message (a serialized waE2E.Message, with its
  messageContextInfo.messageSecret) with a random 32-byte reveal key, AES-GCM,
  a random 12-byte IV and no additional data, and sends a
  ``conditionalRevealMessage`` (type SCHEDULED_MESSAGE: encPayload, encIV,
  revealKeyID = a UUID) instead of it. The stanza carries
  ``<meta type="scheduled_message" st="<unix s>"><key rkid="<uuid>">key</key></meta>``;
  the server keeps the key and reveals the message at ``st``.
* Unscheduling is a protocolMessage MESSAGE_UNSCHEDULE (32) about the original
  id, sent with edit="7" (whatsmeow patch: getEditAttribute) and
  ``<meta><key rkid/></meta>`` (no key bytes).
* The server tells the sender when it revealed it: the mex notification
  xwa2_notify_scheduled_message_post {chat_jid, rkid, status, error_code}
  (whatsmeow patch: forwarded as NewsletterChange, op
  "scheduled_message_post"). Only then does the message enter the chat.

Where the messages live: on WhatsApp's server (the reveal key and the
encrypted payload) until the time; here, in bridge.db's scheduled_messages
table, only what the list and the unschedule need (rkid, chat, id, text, time)
— the pending ones are never in `msgs`. WhatsApp offers no edit: the UI does
cancel + schedule again.

Limits are WhatsApp Web's own: 600 s to 14 days ahead, 30 pending per chat.
Text, photos and videos (the only media WhatsApp Web schedules,
SCHEDULABLE_MEDIA_TYPES): a media is uploaded when scheduled, like any send,
and its message (with the upload's keys) is what gets encrypted into the
wrapper; the same message is kept in the table's `payload` to show it once the
server reveals it. Receiving what somebody else scheduled (the ``..._reveal``
notification) is not handled.

Pure functions first (test_scheduled_messages.py).
"""
import base64
import binascii
import json
import logging
import os
import tempfile
import time
import uuid
from types import SimpleNamespace

from aiohttp import web

import msgmap
import video_message

log = logging.getLogger("bridge")

MIN_SECONDS = 600
MAX_SECONDS = 1209600
MAX_PER_CHAT = 30
MEDIA_KINDS = ("image", "video")        # WAWebScheduledMsgConstants.SCHEDULABLE_MEDIA_TYPES
MAX_MEDIA_BYTES = 45 * 1024 * 1024
KEY_BYTES = 32
IV_BYTES = 12
UNSCHEDULE = 32             # ProtocolMessage.Type.MESSAGE_UNSCHEDULE
SCHEDULED_MESSAGE = 1       # ConditionalRevealMessageType.SCHEDULED_MESSAGE
EXPIRE_GRACE = 900          # s after its time a pending record is given up on (no notification seen)
POST_OP = "scheduled_message_post"


def window_error(due, now):
    """'schedule_out_of_window' when `due` is not 10 minutes to 14 days away."""
    if not isinstance(due, int) or isinstance(due, bool):
        return "schedule_out_of_window"
    return "" if MIN_SECONDS <= due - int(now) <= MAX_SECONDS else "schedule_out_of_window"


def encrypt(plain, key=None, iv=None):
    """(key, iv, ciphertext) with a fresh reveal key and IV unless given."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    key = key or os.urandom(KEY_BYTES)
    iv = iv or os.urandom(IV_BYTES)
    return key, iv, AESGCM(key).encrypt(iv, bytes(plain), None)


def decrypt(key, iv, payload):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(bytes(key)).decrypt(bytes(iv), bytes(payload), None)


def inner_message(text, secret):
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message, MessageContextInfo
    return Message(conversation=text, messageContextInfo=MessageContextInfo(messageSecret=secret))


def inner_media(message, secret):
    """`message` (a built image or video Message) as WhatsApp reveals it: with
    the message secret in its context info."""
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message, MessageContextInfo
    out = Message()
    out.CopyFrom(message)
    out.messageContextInfo.CopyFrom(MessageContextInfo(messageSecret=secret))
    return out


def media_fields(body):
    """(kind, bytes, caption) of a schedule-message body carrying a photo or
    video, or None for a text; ValueError('schedule_invalid') when malformed."""
    data = body.get("base64")
    if data in (None, ""):
        return None
    kind = str(body.get("type") or "")
    if kind not in MEDIA_KINDS or not isinstance(data, str):
        raise ValueError("schedule_invalid")
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("schedule_invalid")
    if not raw or len(raw) > MAX_MEDIA_BYTES:
        raise ValueError("schedule_invalid")
    caption = body.get("message")
    return kind, raw, caption if isinstance(caption, str) else ""


def build_media(client, kind, raw, caption, suffix=None):
    """The image or video Message for `raw`, uploaded now (the build does it)."""
    ext = suffix or (".jpg" if kind == "image" else ".mp4")
    handle, path = tempfile.mkstemp(suffix=ext)
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(raw)
        if kind == "image":
            return client.build_image_message(path, caption=caption or None)
        return video_message.build(client, path, caption or None)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def wrapper(text, rkid, key=None, iv=None, secret=None, inner=None):
    """(wrapper Message, reveal key) for a text, or the media Message `inner`,
    scheduled under `rkid`."""
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message, MessageContextInfo
    secret = secret or os.urandom(32)
    plain = inner_media(inner, secret) if inner is not None else inner_message(text, secret)
    key, iv, payload = encrypt(plain.SerializeToString(), key, iv)
    out = Message(messageContextInfo=MessageContextInfo(messageSecret=secret))
    reveal = out.conditionalRevealMessage       # the class is not exported by name
    reveal.conditionalRevealMessageType = SCHEDULED_MESSAGE
    reveal.encIV, reveal.encPayload, reveal.revealKeyID = iv, payload, rkid
    return out, key


def unschedule_message(chat, msg_id):
    from neonize.proto.waCommon.WACommon_pb2 import MessageKey
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message, ProtocolMessage
    return Message(protocolMessage=ProtocolMessage(
        key=MessageKey(remoteJID=chat, fromMe=True, ID=msg_id), type=UNSCHEDULE))


def _node(tag, attrs=None, content=None):
    out = {"tag": tag}
    if attrs:
        out["attrs"] = attrs
    if content is not None:
        out["content"] = content
    return out


def schedule_nodes(rkid, key, due):
    return [_node("meta", {"type": "scheduled_message", "st": str(int(due))},
                  [_node("key", {"rkid": rkid}, {"bytes": base64.b64encode(key).decode()})])]


def unschedule_nodes(rkid):
    return [_node("meta", {"type": "scheduled_message"}, [_node("key", {"rkid": rkid})])]


def raw_request(chat, message, nodes, msg_id=""):
    request = {"to": chat, "message": base64.b64encode(message.SerializeToString()).decode(),
               "nodes": nodes, "timeout_ms": 30000}
    if msg_id:
        request["id"] = msg_id
    return request


def can_send(client):
    if client is None or not hasattr(client, "send_raw_message"):
        return False
    try:
        from neonize._binder import gocode
    except ImportError:
        return False
    return hasattr(gocode, "SendRawMessage")


def row_wpp(row):
    """What the list route answers for a stored row."""
    chat_w = msgmap.jid_wpp(row["chat"])
    return {"id": f"true_{chat_w}_{row['id']}", "text": row["text"],
            "kind": row.get("kind") or "text",
            "scheduledTime": int(row["due"]), "status": row["status"]}


def post_result(payload):
    """(rkid, ok) of a scheduled_message_post notification's payload."""
    try:
        data = json.loads(payload or "{}")
    except ValueError:
        return "", False
    if not isinstance(data, dict):
        return "", False
    status = str(data.get("status") or "").upper()
    failed = bool(data.get("error_code")) or status in ("FAILED", "FAILURE", "ERROR")
    return str(data.get("rkid") or ""), not failed


def revealed_message(row):
    """(Message, media record) a stored row turns into when revealed."""
    payload = row.get("payload")
    if row.get("kind") in MEDIA_KINDS and payload:
        from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message
        message = Message.FromString(bytes(payload))
        return message, msgmap.media_record_of(message)
    return inner_message(row["text"], b""), None


#: neonize 0.15.0 types the two scheduled-message notifications (whatsmeow
#: ScheduledMessagePost / ScheduledMessageReveal) before they can reach
#: NewsletterChange, so each gets its own handler; an older build never sends them.
TYPED_EVENTS = (("ScheduledMessagePostEv", POST_OP),
                ("ScheduledMessageRevealEv", "scheduled_message_reveal"))


def typed_payload(event):
    """The payload `notified` reads, built from a typed post/reveal event."""
    return json.dumps({"rkid": str(getattr(event, "RevealKeyID", "") or ""),
                       "status": str(getattr(event, "Status", "") or "")})


def register_events(cli, s):
    """Wires neonize's typed scheduled-message events to `notified`."""
    import neonize.events as nev

    for name, op in TYPED_EVENTS:
        event_class = getattr(nev, name, None)
        if event_class is None:
            continue

        def handler(_client, event, op=op):
            try:
                notified(s, op, SimpleNamespace(Payload=typed_payload(event)))
            except Exception:
                log.exception("scheduled message event")

        cli.event(event_class)(handler)


def notified(s, op, event, jid_text=None):
    """A scheduled_message_* notification: the post one puts the revealed text
    in its chat (as a message of mine, at the scheduled time) or marks the
    record failed. Returns True when the event was one of these."""
    if not str(op).startswith("scheduled_message_"):
        return False
    if op != POST_OP:
        log.info("scheduled message notification %s ignored", op)
        return True
    rkid, success = post_result(getattr(event, "Payload", ""))
    row = s.db.scheduled_get(rkid=rkid) if rkid else None
    if row is None or row["status"] != "pending":
        log.info("scheduled message post: unknown or already handled")
        return True
    if not success:
        s.db.scheduled_status(rkid, "failed")
        log.info("scheduled message post: refused by WhatsApp")
        return True
    s.db.scheduled_status(rkid, "sent")
    revealed, raw = revealed_message(row)
    w = msgmap.build(chat=row["chat"], from_me=True, id=row["id"], sender=s.me,
                     ts=row["due"], message=revealed)
    if w is None:
        return True
    s.db.message(row["chat"], w, raw)
    s.db.on_arrival(row["chat"], w["t"], True)
    s.emit("received-message", {"session": s.name, "response": w})
    log.info("scheduled message revealed")
    return True


def register_routes(r, *, session, ok, destination_of, in_thread):
    def error(code, status=400):
        return web.json_response({"status": "error", "code": code}, status=status)

    async def body_of(req):
        try:
            body = await req.json()
        except Exception:
            body = {}
        return body if isinstance(body, dict) else {}

    def chat_of(phone):
        phone = str(phone or "")
        return msgmap.jid_whatsmeow(phone) if "@" in phone else phone

    def usable(s, chat):
        return bool(chat) and not chat.endswith("@newsletter") and not chat.endswith("@broadcast") \
            and s.client is not None and s.status == "CONNECTED" and can_send(s.client)

    async def schedule(req):
        s = session(req)
        body = await body_of(req)
        chat = chat_of(body.get("phone"))
        text, due = body.get("message"), body.get("scheduledTime")
        try:
            media = media_fields(body)
        except ValueError:
            return error("schedule_invalid")
        if media is not None:
            text = media[2]
        if not isinstance(text, str) or (media is None and not text.strip()):
            return error("schedule_invalid")
        if window_error(due, time.time()):
            return error("schedule_out_of_window")
        if not usable(s, chat):
            return error("schedule_unavailable", 503)
        s.db.scheduled_expire(time.time() - EXPIRE_GRACE)
        if len(s.db.scheduled_list(chat)) >= MAX_PER_CHAT:
            return error("schedule_limit")
        rkid = str(uuid.uuid4())
        inner = None
        if media is not None:
            kind, raw, caption = media
            try:
                inner = await in_thread(lambda: build_media(s.client, kind, raw, caption))
            except Exception:
                log.exception("scheduled media upload")
                return error("schedule_failed", 503)
        message, key = wrapper(text, rkid, inner=inner)
        request = raw_request(chat, message, schedule_nodes(rkid, key, due))
        answer = await in_thread(lambda: s.client.send_raw_message(request))
        if not isinstance(answer, dict) or answer.get("error") or not answer.get("id"):
            log.info("scheduling refused (%s)", str((answer or {}).get("error"))[:80])
            return error("schedule_failed", 503)
        s.db.scheduled_put(rkid, chat, answer["id"], text, due,
                           kind=media[0] if media else "text",
                           payload=inner.SerializeToString() if inner is not None else None)
        return ok(status="success", response={"id": f"true_{msgmap.jid_wpp(chat)}_{answer['id']}"})

    async def listing(req):
        s = session(req)
        chat = chat_of((await body_of(req)).get("phone"))
        s.db.scheduled_expire(time.time() - EXPIRE_GRACE)
        return ok(status="success", response=[row_wpp(row) for row in s.db.scheduled_list(chat)])

    async def unschedule(req):
        s = session(req)
        body = await body_of(req)
        chat = chat_of(body.get("phone"))
        _, _, msg_id, _ = s.id_parts(str(body.get("messageId") or ""))
        row = s.db.scheduled_get(msg_id=msg_id)
        if row is None or row["status"] != "pending" or (chat and row["chat"] != chat):
            return error("schedule_not_found", 404)
        if not usable(s, row["chat"]):
            return error("schedule_unavailable", 503)
        request = raw_request(row["chat"], unschedule_message(row["chat"], row["id"]),
                              unschedule_nodes(row["rkid"]))
        answer = await in_thread(lambda: s.client.send_raw_message(request))
        if not isinstance(answer, dict) or answer.get("error"):
            log.info("unscheduling refused (%s)", str((answer or {}).get("error"))[:80])
            return error("schedule_failed", 503)
        s.db.scheduled_status(row["rkid"], "canceled")
        return ok(status="success")

    r.add_post("/api/{tok}/schedule-message", schedule)
    r.add_post("/api/{tok}/scheduled-messages", listing)
    r.add_post("/api/{tok}/unschedule-message", unschedule)
