"""Which own messages can be sent again by hand, and with what.

A send that failed (``_send_failed``: the queue gave up) or that WinZapp never
saw confirmed (``_send_unconfirmed``: it timed out with an unknown outcome)
gets "Try sending again" in the message's menu and on its key. It is never
retried automatically: an unconfirmed one may have gone out, so trying again
is the user's call.

A text resends its wire text. An attachment resends the file it was sent
from, recorded on the pending row as ``RESEND_PATH_KEY`` when it was queued
(ui/conversation_panel/attachments.py); without that file (moved or deleted)
there is nothing to send again. A voice message, a contact card and a poll have
no such file: their pending row keeps under ``RESEND_DATA_KEY`` what the queue
was given, the voice message as its encrypted playback copy.
"""

import os

#: The file an attachment was sent from, kept on its pending row.
RESEND_PATH_KEY = "_resend_path"

#: What a voice message, contact card or poll was sent from, on its pending row:
#: ("voice", the .msv copy, its mimetype), ("contact", contact) or ("poll", poll).
RESEND_DATA_KEY = "_resend_data"

_MEDIA_TYPES = {
    "imageMessage": "image",
    "videoMessage": "video",
    "audioMessage": "audio",
    "documentMessage": "document",
}


def needs_resend(msg) -> bool:
    """An own message whose send failed or was never confirmed."""
    if not isinstance(msg, dict) or not (msg.get("key") or {}).get("fromMe"):
        return False
    return msg.get("_send_failed") is True or msg.get("_send_unconfirmed") is True


def resend_request(msg, file_exists=os.path.isfile):
    """What sending *msg* again would send: ``("text", text)``,
    ``("media", path, media_type, caption)``, the ``RESEND_DATA_KEY`` value of a
    voice message, contact card or poll, or None when nothing can be."""
    if not needs_resend(msg):
        return None
    body = msg.get("message") or {}
    msg_type = msg.get("messageType", "")
    if msg_type in ("conversation", "extendedTextMessage", ""):
        text = body.get("conversation") or (body.get("extendedTextMessage") or {}).get("text") or ""
        return ("text", text) if isinstance(text, str) and text else None
    data = msg.get(RESEND_DATA_KEY)
    if data:
        return tuple(data) if data[0] != "voice" or file_exists(data[1]) else None
    media_type = _MEDIA_TYPES.get(msg_type)
    path = msg.get(RESEND_PATH_KEY)
    if media_type is None or not isinstance(path, str) or not path or not file_exists(path):
        return None
    inner = body.get(msg_type) if isinstance(body.get(msg_type), dict) else {}
    caption = inner.get("caption") if isinstance(inner.get("caption"), str) else ""
    return ("media", path, media_type, caption)
