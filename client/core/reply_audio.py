"""The audio of a spoken reply from Muse, Meta AI's own chat.

It does not come as an audio message: the reply is a ``rich_response`` with its
text, and `unifiedResponse` carries a JSON envelope naming the file. The row
stays the text it is, with the audio kept beside it (KEY, inside `message`), and
the voice message machinery plays it, as with a sticker with sound
(core/sticker_sound.py). The bridge downloads it (neonize_bridge/muse.py).
"""
import json

KEY = "replyAudio"


def reply_audio_from_wpp(wpp_msg) -> dict:
    """{mimetype, seconds, fileLength} of the reply's first audio, or {}."""
    unified = wpp_msg.get("unifiedResponse") if isinstance(wpp_msg, dict) else None
    payload = unified.get("passthrough_payload") if isinstance(unified, dict) else None
    envelope = payload.get("jarvis_envelope") if isinstance(payload, dict) else None
    try:
        files = json.loads(envelope).get("file_metadata")
    except (TypeError, ValueError, AttributeError):
        return {}
    for item in files.values() if isinstance(files, dict) else ():
        media = item.get("encrypted_media") if isinstance(item, dict) else None
        if not isinstance(media, dict) or media.get("media_type") != "audio" \
                or not media.get("direct_path"):
            continue
        try:
            return {"mimetype": media.get("mime_type") or "audio/mpeg",
                    "seconds": int(media.get("seconds") or 0),
                    "fileLength": int(media.get("file_length") or 0)}
        except (TypeError, ValueError):
            return {}
    return {}


def reply_audio(msg) -> dict:
    """The audio kept with a stored reply, or {}."""
    message = msg.get("message") if isinstance(msg, dict) else None
    audio = message.get(KEY) if isinstance(message, dict) else None
    return audio if isinstance(audio, dict) else {}


def reply_as_audio_message(msg) -> dict:
    """The reply `msg` seen as an audio message with its own id, or {}."""
    audio = reply_audio(msg)
    if not audio:
        return {}
    synthetic = dict(msg)
    synthetic["messageType"] = "audioMessage"
    synthetic["message"] = {"audioMessage": dict(audio)}
    return synthetic


def take_reply_audio(existing, incoming) -> bool:
    """Copy onto the stored reply the audio that arrived after its text."""
    audio = reply_audio(incoming)
    if not audio or reply_audio(existing) == audio or not isinstance(existing.get("message"), dict):
        return False
    existing["message"][KEY] = dict(audio)
    return True
