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
    """The i18n key naming that sticker: plain, animated, with sound."""
    from core.stickers import kind_key
    return kind_key(sticker_message)


def has_sound(sticker_message) -> bool:
    """Whether the `stickerMessage` dict of a stored message is a sticker with sound."""
    return isinstance(sticker_message, dict) and bool(sticker_message.get("stickerAudio"))


#: What WinZapp accepts as a sticker's sound (WhatsApp Web itself limits it to
#: 1,000,000 bytes); anything bigger is never downloaded or kept.
MAX_SOUND_BYTES = 1_000_000


def sound_as_audio_message(msg) -> dict:
    """The stored sticker `msg` seen as an audio message, so the voice message
    machinery (download, encrypted file, player) plays its sound unchanged; {}
    when the sticker has no sound.

    It keeps the sticker's own key (the file lands in voice_messages/ under the
    sticker's id, where nothing else lives) and says `soundSticker`, which makes
    the download check that it really got a sound: if the sound's link expired,
    the server's recovery would hand back the sticker picture instead."""
    sticker = (msg.get("message") or {}).get("stickerMessage") if isinstance(msg, dict) else None
    if not has_sound(sticker):
        return {}
    sound = sticker["stickerAudio"]
    try:
        if int(sound.get("size") or 0) > MAX_SOUND_BYTES:
            return {}       # declared too big: not even fetched
        seconds = int(sound.get("duration") or 0)
        length = int(sound.get("size") or 0)
    except (TypeError, ValueError):
        return {}
    audio = {"directPath": sound.get("directPath", ""),
             "url": sound.get("deprecatedMms3Url", ""),
             "mediaKey": sound.get("mediaKey", ""),
             "mimetype": sound.get("mimetype") or "audio/ogg; codecs=opus",
             "seconds": seconds,
             "fileLength": length}
    synthetic = dict(msg)
    synthetic["messageType"] = "audioMessage"
    synthetic["soundSticker"] = True
    synthetic["message"] = {"audioMessage": audio}
    return synthetic


def looks_like_sound(data) -> bool:
    """Whether downloaded bytes are a playable sound and not the sticker's own
    picture (a WebP) or something else: ogg, mp4/m4a or mp3, at most
    MAX_SOUND_BYTES."""
    if not isinstance(data, (bytes, bytearray)) or not 16 < len(data) <= MAX_SOUND_BYTES:
        return False
    head = bytes(data[:16])
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return False
    return (head[:4] == b"OggS" or b"ftyp" in head[:12]
            or head[:3] == b"ID3" or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"))
