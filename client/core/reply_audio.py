"""The audio of a spoken reply from Muse, Meta AI's own chat.

It does not come as an audio message: the reply is a ``rich_response`` with its
text, and `unifiedResponse` carries a JSON envelope naming the file. The row
stays the text it is, with the audio kept beside it (KEY, inside `message`), and
the voice message machinery plays it, as with a sticker with sound
(core/sticker_sound.py). The bridge downloads it (neonize_bridge/muse.py): on WPPConnect the
row is an ordinary text, since nothing there is known to download the file.
"""
import base64
import json

from core.connection_engine import NEONIZE, loaded_engine

KEY = "replyAudio"


def reply_audio_from_wpp(wpp_msg) -> dict:
    """{mimetype, seconds, fileLength} of the reply's first complete audio, or {}."""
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
                or not _downloadable(media):
            continue
        try:
            return {"mimetype": media.get("mime_type") or "audio/mpeg",
                    "seconds": int(media.get("seconds") or 0),
                    "fileLength": int(media.get("file_length") or 0)}
        except (TypeError, ValueError):
            continue
    return {}


def _downloadable(media) -> bool:
    """Whether the bridge can download *media*: the parts it needs are there.
    The same choice as neonize_bridge/muse.py audio_record(), which runs in
    another process; tests/test_reply_audio.py compares the two."""
    try:
        int(media.get("media_key_timestamp_ms") or 0)
        return bool(media.get("direct_path")) and all(
            base64.b64decode(media[name], validate=True)
            for name in ("media_key_b64", "file_sha256_b64", "file_enc_sha256_b64"))
    except (KeyError, TypeError, ValueError):
        return False


def reply_audio(msg) -> dict:
    """The audio kept with a stored reply, or {}."""
    message = msg.get("message") if isinstance(msg, dict) else None
    audio = message.get(KEY) if isinstance(message, dict) else None
    return audio if isinstance(audio, dict) else {}


def playable_reply_audio(main_window, msg) -> dict:
    """The audio of a stored reply that this engine can play, or {}."""
    return reply_audio(msg) if loaded_engine(main_window) == NEONIZE else {}


def reply_as_audio_message(msg) -> dict:
    """The reply `msg` seen as an audio message with its own id, or {}."""
    audio = reply_audio(msg)
    if not audio:
        return {}
    synthetic = dict(msg)
    synthetic["messageType"] = "audioMessage"
    synthetic["message"] = {"audioMessage": dict(audio)}
    return synthetic


def replace_message(existing, message) -> None:
    """Give the stored record a new *message*, keeping the audio it already had
    when the new copy came without one."""
    audio = reply_audio(existing)
    if audio and isinstance(message, dict) and KEY not in message:
        message = {**message, KEY: audio}
    existing["message"] = message


def take_reply_audio(existing, incoming) -> bool:
    """Copy onto the stored reply the audio that arrived after its text."""
    audio = reply_audio(incoming)
    if not audio or reply_audio(existing) == audio or not isinstance(existing.get("message"), dict):
        return False
    existing["message"][KEY] = dict(audio)
    return True
