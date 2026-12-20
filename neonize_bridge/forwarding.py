"""Forwarding stored messages: text, location and contact cards rebuilt from
the record the client reads (msgmap.py writes it), and plaintext media
(channel posts) downloaded and re-uploaded encrypted.

A text message keeps its link preview (title, description, address) when the
caller asks for it; the thumbnail is not stored, so the card goes without one,
as the cards WinZapp sends itself do. A location keeps its point, its name and its address; a live location goes
as the point where it was last seen, as WhatsApp's own forward does. A
contact card goes as one `contactMessage`, a set of cards as a
`contactsArrayMessage` with the set's name. Anything else is None: the route
answers 501, as before.
"""
import re

MAX_FALLBACK_TEXT = 65536

_CARD = re.compile(r"BEGIN:VCARD.*?END:VCARD", re.S | re.I)
_NAME = re.compile(r"^FN[;:](?:[^:\r\n]*:)?(.*)$", re.M | re.I)


def _forwarded():
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import ContextInfo
    return ContextInfo(isForwarded=True, forwardingScore=1)


def described(data):
    """The text message the client describes, as a stored record, or None.

    The store only holds what this device received and decrypted, so a message
    that arrived while the account was on another engine, or that this device
    could not decrypt, is not there although the client shows it. The client
    sends its text with the forward; it is used only when the store misses,
    and only for text (media needs the keys the store would have kept)."""
    if not isinstance(data, dict) or data.get("type") != "chat":
        return None
    body = data.get("body")
    if not isinstance(body, str) or not body.strip():
        return None
    return {"type": "chat", "body": body[:MAX_FALLBACK_TEXT]}


def card_name(card) -> str:
    match = _NAME.search(card)
    return match.group(1).strip() if match else ""


def plain_forward(original, keep_preview=False):
    """The Message that forwards the stored record `original`, or None.

    `keep_preview`: a text message goes with the link preview it was stored
    with, if it has one."""
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import (
        ContactMessage, ContactsArrayMessage, ExtendedTextMessage, LocationMessage, Message)
    kind = original.get("type")
    if kind == "chat" and original.get("body"):
        text = ExtendedTextMessage(text=original["body"], contextInfo=_forwarded())
        title = str(original.get("title") or "")
        description = str(original.get("description") or "")
        if keep_preview and (title or description):
            text.title = title
            text.description = description
            # in the proto the page address is matchedText (msgmap.link_preview_fields)
            text.matchedText = str(original.get("canonicalUrl") or "")
        return Message(extendedTextMessage=text)
    if kind in ("location", "liveLocation"):
        lat, lng = original.get("lat"), original.get("lng")
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (lat, lng)):
            return None
        name = (original.get("body") or "") if kind == "location" else ""
        place = original.get("loc") or ""
        location = LocationMessage(degreesLatitude=lat, degreesLongitude=lng,
                                   contextInfo=_forwarded())
        if name:
            location.name = name
        if place and place != name and kind == "location":
            location.address = place
        return Message(locationMessage=location)
    if kind == "vcard":
        cards = _CARD.findall(original.get("body") or "")
        if not cards:
            return None
        if len(cards) == 1:
            return Message(contactMessage=ContactMessage(
                displayName=original.get("displayName") or card_name(cards[0]),
                vcard=cards[0], contextInfo=_forwarded()))
        return Message(contactsArrayMessage=ContactsArrayMessage(
            displayName=original.get("displayName") or "",
            contacts=[ContactMessage(displayName=card_name(c), vcard=c) for c in cards],
            contextInfo=_forwarded()))
    return None


def is_plaintext(message):
    """True when `message` carries media with no mediaKey: a channel post.

    Channel media sits on the CDN unencrypted, so the stored record has no
    key. Re-sending that proto to a person is acked by the server and then
    never delivered (the recipient's app cannot fetch a plaintext blob as
    encrypted media), so a forward has to download and re-upload it.
    """
    import msgmap
    field = msgmap.media_field(message)
    return bool(field) and not getattr(getattr(message, field), "mediaKey", b"")


def _uploaded(sub, upload):
    """Point a media submessage at a fresh encrypted upload."""
    import time
    sub.URL = upload.url
    sub.directPath = upload.DirectPath
    sub.mediaKey = upload.MediaKey
    sub.fileEncSHA256 = upload.FileEncSHA256
    sub.fileSHA256 = upload.FileSHA256
    sub.fileLength = upload.FileLength
    if hasattr(sub, "mediaKeyTimestamp"):
        sub.mediaKeyTimestamp = int(time.time())
    return sub


def _mark_forwarded(message):
    import msgmap
    inner = msgmap.unwrap(message)      # a sticker with sound sits in a wrapper
    field = msgmap.media_field(inner)
    if field:
        context = getattr(inner, field).contextInfo
        context.isForwarded = True
        context.forwardingScore = 1
    return message


def _sticker_forward(client, message, sub):
    """A channel sticker, re-uploaded encrypted, sound included.

    Built by hand rather than with neonize's sticker builder: that one
    re-encodes the webp and has nowhere to put the sound a sticker carries
    (stickerMessage.audioMessage, wrapped in audioStickerMessage) or the
    forwarded mark. A failed sound download raises: sending the sticker
    mute without saying so would be worse than failing the forward.
    """
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import (
        AudioMessage, FutureProofMessage, Message, StickerMessage)
    from neonize.utils.enum import MediaType

    import msgmap
    data = client.download_any(message)
    sticker = StickerMessage()
    for name in ("mimetype", "height", "width", "isAnimated", "accessibilityLabel",
                 "isAiSticker", "premium", "isLottie", "isAvatar", "firstFrameLength",
                 "emojis"):
        # HasField, not hasattr: every proto field "exists", and copying an
        # unset one would mark it present (premium=0, isLottie=false...)
        if sub.HasField(name):
            setattr(sticker, name, getattr(sub, name))
    _uploaded(sticker, client.upload(data, MediaType.MediaImage))
    sound_msg = msgmap.sound_of_sticker(message)
    if sound_msg is None:
        return _mark_forwarded(Message(stickerMessage=sticker))
    sound = client.download_any(sound_msg)
    old = sound_msg.audioMessage
    audio = AudioMessage(mimetype=old.mimetype, seconds=old.seconds, PTT=False)
    if old.waveform:
        audio.waveform = old.waveform
    _uploaded(audio, client.upload(sound, MediaType.MediaAudio))
    sticker.audioMessage.CopyFrom(audio)
    return _mark_forwarded(Message(audioStickerMessage=FutureProofMessage(
        message=Message(stickerMessage=sticker))))


def reupload_forward(client, message, original, keep_voice=False):
    """The Message that forwards plaintext media, downloaded and re-uploaded
    encrypted, marked forwarded. Download/upload errors propagate: the
    route answers them, never a silent 501 or a mute sticker."""
    import audio_message
    import msgmap
    import video_message
    field = msgmap.media_field(message)
    sub = getattr(message, field)
    if field == "stickerMessage":
        return _sticker_forward(client, message, sub)
    data = client.download_any(message)
    caption = original.get("caption") or None
    if field == "imageMessage":
        rebuilt = client.build_image_message(data, caption=caption)
    elif field == "videoMessage":
        rebuilt = video_message.build(client, data, caption)
    elif field == "audioMessage":
        rebuilt = audio_message.build(client, data,
                                      ptt=bool(sub.PTT and keep_voice))
    elif field == "documentMessage":
        rebuilt = client.build_document_message(
            data, caption,
            filename=original.get("filename") or sub.fileName or None,
            mimetype=sub.mimetype or None)
    else:
        return None
    return _mark_forwarded(rebuilt)
