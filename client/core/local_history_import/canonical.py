"""Build canonical WinZapp message dictionaries from imported records."""

from __future__ import annotations

from core.local_history_import.jid_normalize import clean_imported_name
from core.local_history_import.models import ImportedMessage


def normalize_timestamp(ts: int | float | None) -> int:
    """Convert seconds or milliseconds to integer Unix seconds."""
    if ts is None:
        return 0
    try:
        value = int(ts)
    except (TypeError, ValueError):
        return 0
    if value > 1_000_000_000_000:
        value //= 1000
    return max(0, value)


def _context_info(item: ImportedMessage) -> dict | None:
    if not item.quoted_id and not item.quoted_text:
        return None
    ctx: dict = {}
    if item.quoted_id:
        ctx["stanzaId"] = item.quoted_id
    if item.quoted_participant:
        ctx["participant"] = item.quoted_participant
    if item.quoted_text:
        ctx["quotedMessage"] = {"conversation": item.quoted_text}
    return ctx


def build_canonical_message(
    item: ImportedMessage,
    resolved_chat_jid: str,
    resolved_participant: str = "",
) -> dict:
    """Return a dict matching WinZapp's canonical pipeline message shape."""
    key: dict = {
        "remoteJid": resolved_chat_jid,
        "fromMe": bool(item.from_me),
        "id": item.msg_id,
    }
    if item.is_group and resolved_participant and not item.from_me:
        key["participant"] = resolved_participant

    ctx = _context_info(item)
    msg_type = item.message_type or "conversation"
    media = item.media
    message_body: dict

    if msg_type in ("conversation", "extendedTextMessage"):
        if ctx:
            msg_type = "extendedTextMessage"
            message_body = {"extendedTextMessage": {"text": item.text, "contextInfo": ctx}}
        else:
            msg_type = "conversation"
            message_body = {"conversation": item.text}
    elif msg_type == "imageMessage":
        inner: dict = {
            "caption": item.caption,
            "url": "",
            "mimetype": (media.mimetype if media and media.mimetype else "image/jpeg"),
            "mediaKey": "",
        }
        if media and media.file_size > 0:
            inner["fileLength"] = int(media.file_size)
        if ctx:
            inner["contextInfo"] = ctx
        message_body = {"imageMessage": inner}
    elif msg_type == "videoMessage":
        inner = {
            "caption": item.caption,
            "seconds": int(media.duration) if media else 0,
            "gifPlayback": bool(media.is_gif) if media else False,
            "ptv": False,
            "url": "",
            "mimetype": (media.mimetype if media and media.mimetype else "video/mp4"),
            "mediaKey": "",
        }
        if media and media.file_size > 0:
            inner["fileLength"] = int(media.file_size)
        if ctx:
            inner["contextInfo"] = ctx
        message_body = {"videoMessage": inner}
    elif msg_type == "audioMessage":
        inner = {
            "seconds": int(media.duration) if media else 0,
            "url": "",
            "mimetype": (media.mimetype if media and media.mimetype else "audio/ogg; codecs=opus"),
            "mediaKey": "",
        }
        if media and media.is_ptt:
            inner["ptt"] = True
        if media and media.filename:
            inner["fileName"] = media.filename
        if media and media.file_size > 0:
            inner["fileLength"] = int(media.file_size)
        if ctx:
            inner["contextInfo"] = ctx
        message_body = {"audioMessage": inner}
    elif msg_type == "documentMessage":
        inner = {
            "caption": item.caption,
            "fileName": (media.filename if media and media.filename else "Document"),
            "fileLength": int(media.file_size) if media and media.file_size > 0 else 0,
            "url": "",
            "mimetype": (media.mimetype if media else ""),
            "mediaKey": "",
        }
        if ctx:
            inner["contextInfo"] = ctx
        message_body = {"documentMessage": inner}
    elif msg_type == "stickerMessage":
        inner = {
            "url": "",
            "mimetype": (media.mimetype if media and media.mimetype else "image/webp"),
            "mediaKey": "",
        }
        if ctx:
            inner["contextInfo"] = ctx
        message_body = {"stickerMessage": inner}
    elif msg_type in ("locationMessage", "liveLocationMessage"):
        inner = {
            "degreesLatitude": item.latitude,
            "degreesLongitude": item.longitude,
            "name": item.location_name or item.text or "",
        }
        if ctx:
            inner["contextInfo"] = ctx
        message_body = {msg_type: inner}
    elif msg_type == "contactMessage":
        inner = {
            "displayName": item.vcard_name or item.text or "",
            "vcard": item.vcard_text or "",
        }
        if ctx:
            inner["contextInfo"] = ctx
        message_body = {"contactMessage": inner}
    else:
        msg_type = "conversation"
        message_body = {"conversation": item.text or item.caption or ""}

    record: dict = {
        "key": key,
        "message": message_body,
        "messageType": msg_type,
        "messageTimestamp": normalize_timestamp(item.timestamp),
        "pushName": clean_imported_name(item.participant_name),
        "status": 3 if item.from_me else 0,
        "_imported_local": True,
    }
    if item.starred:
        record["starred"] = True
    return record
