"""Stickers with sound.

A sticker with sound reaches WinZapp as a sticker plus a `stickerAudio` record
(WhatsApp Web's own field, also filled by the Neonize bridge): the path, key and
length of the sound, which is downloaded and decrypted as an audio with its own
key. The sound is stored as a voice message is (voice_messages/<id>.msv, under
the sticker's id) and played by the same player.
"""

import logging

from core.media_on_disk import already_stored, stored_id

#: WhatsApp Web's own cap on the sound (WAWebSoundStickerAudioPlayer).
MAX_BYTES = 1_000_000

#: Marks a download request as "the sound of this sticker, not its picture": the
#: Neonize bridge needs telling, WPPConnect decrypts what the request describes.
REQUEST_FLAG = "stickerSound"

#: What is kept of the record: enough to download the sound later, nothing else.
_FIELDS = ("directPath", "deprecatedMms3Url", "mediaKey", "mediaKeyTimestamp",
           "filehash", "encFilehash", "size", "mimetype", "duration")


def sticker_audio_from_wpp(wpp_msg) -> dict:
    """The `stickerAudio` record of a WPPConnect/bridge message, trimmed to
    _FIELDS, or {} when the message has none usable."""
    record = wpp_msg.get("stickerAudio") if isinstance(wpp_msg, dict) else None
    if not isinstance(record, dict):
        return {}
    if not (record.get("directPath") or record.get("deprecatedMms3Url")):
        return {}
    return {name: record[name] for name in _FIELDS if record.get(name) not in (None, "")}


def label_key(sticker_message) -> str:
    """The i18n key naming that sticker."""
    return "sticker_with_sound" if has_sound(sticker_message) else "sticker"


def has_sound(sticker_message) -> bool:
    """Whether the `stickerMessage` dict of a stored message is a sticker with sound."""
    return isinstance(sticker_message, dict) and bool(sticker_message.get("stickerAudio"))


def sound_of(msg) -> dict:
    """The sound record of a stored message that is a sticker with sound, or {}."""
    if not isinstance(msg, dict) or msg.get("messageType") != "stickerMessage":
        return {}
    content = msg.get("message")
    sticker = content.get("stickerMessage") if isinstance(content, dict) else None
    return sticker["stickerAudio"] if has_sound(sticker) else {}


def seconds(msg) -> int:
    try:
        return int(sound_of(msg).get("duration") or 0)
    except (TypeError, ValueError):
        return 0


def _size(sound) -> int:
    try:
        return int(sound.get("size") or 0)
    except (TypeError, ValueError):
        return 0


def download_request(msg) -> dict:
    """The sound described as an audio message under the sticker's own key, which
    is what the media download understands: it decrypts with the audio key."""
    sound = sound_of(msg)
    audio = {"directPath": sound.get("directPath"), "mediaKey": sound.get("mediaKey"),
             "mimetype": sound.get("mimetype"), "fileLength": _size(sound)}
    if sound.get("deprecatedMms3Url"):
        audio["url"] = sound["deprecatedMms3Url"]
    return {"key": dict(msg.get("key") or {}), "messageType": "audioMessage",
            "message": {"audioMessage": audio}, "size": _size(sound), REQUEST_FLAG: True}


def is_sound(data) -> bool:
    """Whether the bytes are an Ogg or MP4 file, the two a sound may be. WPPConnect
    answers a failed download by fetching the message again, which yields the
    sticker's picture: that must not be saved as its sound."""
    return bool(data) and len(data) <= MAX_BYTES and (
        data[:4] == b"OggS" or data[4:8] == b"ftyp")


def download(main_window, msg, timeout=60) -> bool:
    """Fetches and saves the sound; True only when this call wrote the file."""
    sound = sound_of(msg)
    if not sound or not sound.get("mediaKey") or _size(sound) > MAX_BYTES:
        return False
    if already_stored(msg, "audioMessage"):
        return False
    if main_window.is_media_cleaned(stored_id((msg.get("key") or {}).get("id"))):
        main_window._say_media_cleaned()
        return False
    if not getattr(main_window, "_wa_connected", False):
        return False
    data = main_window.fetch_media_bytes(download_request(msg), timeout=timeout)
    if not is_sound(data):
        if data:
            logging.warning("[sticker sound] the download is not a sound (%d bytes)", len(data))
        return False
    return main_window.save_audio_locally(msg, data)
