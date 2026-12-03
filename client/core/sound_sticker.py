"""A sticker with sound.

WhatsApp Web serialises it as an ordinary sticker message carrying
`stickerAudio`, the descriptor of the sound (the proto's
`stickerMessage.audioMessage`); the Neonize bridge answers in the same shape.
WinZapp keeps the descriptor on the `stickerMessage` and names the row after it.
The whole of it is stored (in the encrypted database), keys and paths included:
the sound cannot be fetched later without them.

A quoted sound sticker reads as a plain one: WhatsApp Web leaves the sound out
of a quoted message.
"""

FIELD = "stickerAudio"

#: The sound formats WhatsApp Web accepts (WAWebSoundStickerUtils).
_MIMETYPES = frozenset({"audio/ogg; codecs=opus", "audio/mp4", "audio/m4a", "audio/x-m4a"})

_LOCATIONS = ("directPath", "deprecatedMms3Url")

_KEPT = _LOCATIONS + ("mediaKey", "mediaKeyTimestamp", "filehash", "encFilehash",
                      "size", "mimetype", "duration")


def descriptor(raw):
    """The part of a raw `stickerAudio` worth storing, or None when there is no
    sound behind it: no place to fetch it from, or a format WhatsApp refuses."""
    if not isinstance(raw, dict):
        return None
    if str(raw.get("mimetype") or "").lower() not in _MIMETYPES:
        return None
    if not any(raw.get(name) for name in _LOCATIONS):
        return None
    return {name: raw[name] for name in _KEPT if raw.get(name) not in (None, "")}


def label(msg_obj, i18n) -> str:
    """What a stickerMessage is called: with sound, or a plain sticker."""
    sticker = msg_obj.get("stickerMessage") if isinstance(msg_obj, dict) else None
    if isinstance(sticker, dict) and sticker.get(FIELD):
        return i18n.t("sticker_with_sound")
    return i18n.t("sticker")
