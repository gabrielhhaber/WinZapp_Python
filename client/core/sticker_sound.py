"""Stickers with sound.

A sticker with sound reaches WinZapp as a sticker plus a `stickerAudio` record
(WhatsApp Web's own field, also filled by the Neonize bridge): the path, key and
length of the sound, which is downloaded and decrypted as an audio with its own
key. Here only the record is kept and recognised; playing it is separate.
"""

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
