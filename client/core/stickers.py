"""Stickers: what WinZapp keeps of a received one, how it names it, and the
*descriptor* both engines exchange to send or favourite one.

A received sticker is stored as `stickerMessage` (see core/sticker_sound.py for
its sound). Next to the picture's own keys, WhatsApp says whether it is
animated (a Lottie sticker always is), made with AI or an avatar, which emojis
it stands for and, in the newest ones, an accessibility label written by its
author: `sticker_details_from_wpp()` keeps those, and `sticker_line()` reads
them out, so a blind user hears more than "sticker".

A *descriptor* is one sticker as WhatsApp Web's StickerModel describes it
(filehash, encFilehash, directPath, mediaKey, mimetype, size, width, height,
plus the flags above and `stickerAudio`). Favourites, recent stickers and
the WhatsApp sticker store all hand out descriptors; the engines send one
without uploading anything, because the file is already on WhatsApp's
servers. The store itself is read by core/sticker_store.py.

A sticker pack shared in a chat (`stickerPackMessage`) is kept by
`sticker_pack_from_wpp()` and read by `sticker_pack_line()`.
"""

#: The keys a descriptor may carry; anything else is dropped on the way to an
#: engine.
DESCRIPTOR_FIELDS = (
    "id", "filehash", "encFilehash", "directPath", "mediaKey", "mediaKeyTimestamp",
    "deprecatedMms3Url", "mimetype", "width", "height", "size", "isAnimated",
    "isLottie", "isAvatar", "isAiSticker", "premium", "emojis",
    "accessibilityLabel", "packId", "packName", "packPublisher", "stickerAudio")

#: The keys of a descriptor's sound (WhatsApp Web's own `stickerAudio`).
SOUND_FIELDS = ("directPath", "deprecatedMms3Url", "mediaKey", "mediaKeyTimestamp",
                "filehash", "encFilehash", "size", "mimetype", "duration")

LOTTIE_MIMETYPE = "application/was"
STICKER_MIMETYPES = ("image/webp", LOTTIE_MIMETYPE)

#: WhatsApp's MessageAssociation type for a sticker sent as a reaction
#: (WAWebMessageAssociation.flow: STICKER_ANNOTATION).
STICKER_ANNOTATION = "STICKER_ANNOTATION"

#: WhatsApp's own ceiling for one pack (WAWebStickerPackLimits).
MAX_STICKERS_PER_PACK = 60

#: Longer than any emoji (a family is 7 characters, a regional flag 7): what
#: exceeds it was made up by the sender.
MAX_EMOJI_CHARS = 32


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def emoji_list(value) -> list:
    """The emojis of a sticker as a list, whether WhatsApp gave a list or the
    proto's space-separated string."""
    if isinstance(value, str):
        value = value.split(" ")
    if not isinstance(value, (list, tuple)):
        return []
    emojis = (e.strip() for e in value if isinstance(e, str))
    return [e for e in emojis if e and len(e) <= MAX_EMOJI_CHARS][:12]


def accessibility_label(value) -> str:
    """The author's description: a string, or the store's list of strings."""
    if isinstance(value, (list, tuple)):
        value = " ".join(v.strip() for v in value if isinstance(v, str) and v.strip())
    return _text(value)[:500]


def _key_id(value) -> str:
    """A message key's serialized id, from a string or a {_serialized|id} dict."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return _text(value.get("_serialized")) or _text(value.get("id"))
    return ""


def sticker_details_from_wpp(wpp_msg) -> dict:
    """What WinZapp keeps of a WPPConnect/bridge sticker message, beyond its
    keys: the flags that change how it is named, its emojis, its accessibility
    label and, for a sticker sent as a reaction, the id it reacts to."""
    if not isinstance(wpp_msg, dict):
        return {}
    media = wpp_msg.get("mediaData") if isinstance(wpp_msg.get("mediaData"), dict) else {}

    def pick(name):
        value = wpp_msg.get(name)
        return media.get(name) if value is None else value

    out = {}
    for name in ("isAnimated", "isLottie", "isAvatar", "isAiSticker"):
        if pick(name):
            out[name] = True
    emojis = emoji_list(pick("emojis"))
    if emojis:
        out["emojis"] = emojis
    label = accessibility_label(pick("accessibilityLabel"))
    if label:
        out["accessibilityLabel"] = label
    if str(wpp_msg.get("associationType") or "").upper() == STICKER_ANNOTATION \
            or wpp_msg.get("kind") == "AssociatedSticker":
        parent = _key_id(wpp_msg.get("parentMsgKey"))
        if parent:
            out["reactionTo"] = parent
    return out


def is_animated(sticker) -> bool:
    """A favourite keeps only the file's fields: a Lottie one is known by its
    mimetype."""
    return isinstance(sticker, dict) and bool(
        sticker.get("isAnimated") or sticker.get("isLottie")
        or sticker.get("mimetype") == LOTTIE_MIMETYPE)


def _sound(sticker) -> dict:
    sound = sticker.get("stickerAudio") if isinstance(sticker, dict) else None
    return sound if isinstance(sound, dict) and sound else {}


def kind_key(sticker) -> str:
    """The i18n key naming the sticker's kind: plain, animated, with sound."""
    animated, sound = is_animated(sticker), bool(_sound(sticker))
    if animated and sound:
        return "sticker_animated_with_sound"
    if sound:
        return "sticker_with_sound"
    if animated:
        return "sticker_animated"
    return "sticker"


def _flag_parts(sticker, i18n) -> list:
    parts = []
    if sticker.get("isAvatar"):
        parts.append(i18n.t("sticker_part_avatar"))
    if sticker.get("isAiSticker"):
        parts.append(i18n.t("sticker_part_ai"))
    return parts


def sticker_line(sticker, i18n) -> str:
    """The message list's words for a stored `stickerMessage`: its kind, then
    what it shows (the author's label, else its emojis)."""
    sticker = sticker if isinstance(sticker, dict) else {}
    parts = [i18n.t(kind_key(sticker)), *_flag_parts(sticker, i18n)]
    if sticker.get("reactionTo"):
        parts.append(i18n.t("sticker_part_reaction"))
    label = accessibility_label(sticker.get("accessibilityLabel"))
    emojis = " ".join(emoji_list(sticker.get("emojis")))
    if label:
        parts.append(label)
    if emojis:
        parts.append(emojis)
    return ", ".join(p for p in parts if p)


def descriptor_line(sticker, number, i18n) -> str:
    """A row of the sticker picker: what the sticker shows first (that is what
    tells two stickers apart; the description before the emojis, so typing its
    first letters finds it), then its kind; "sticker 3" when it says nothing
    about itself."""
    sticker = sticker if isinstance(sticker, dict) else {}
    label = accessibility_label(sticker.get("accessibilityLabel"))
    emojis = " ".join(emoji_list(sticker.get("emojis")))
    head = [p for p in (label, emojis) if p]
    if not head:
        head = [i18n.t("sticker_numbered").format(number=number)]
    tail = []
    if is_animated(sticker):
        tail.append(i18n.t("sticker_part_animated"))
    if _sound(sticker):
        tail.append(i18n.t("sticker_part_sound"))
    tail.extend(_flag_parts(sticker, i18n))
    if sticker.get("premium"):
        tail.append(i18n.t("sticker_part_premium"))
    return ", ".join(head + tail)


def _clean_sound(sound) -> dict:
    if not isinstance(sound, dict):
        return {}
    out = {k: sound[k] for k in SOUND_FIELDS if sound.get(k) not in (None, "")}
    if not (out.get("directPath") or out.get("deprecatedMms3Url")) or not out.get("mediaKey"):
        return {}
    return out


def clean_descriptor(sticker) -> dict:
    """A descriptor trimmed to DESCRIPTOR_FIELDS, or {} when it cannot be sent
    as is: without its filehash, key and path WhatsApp has nothing to point to."""
    if not isinstance(sticker, dict):
        return {}
    # False and 0 say nothing a missing key does not (an unknown timestamp,
    # a sticker that is not animated): dropped, so they never look like data.
    out = {k: sticker[k] for k in DESCRIPTOR_FIELDS
           if sticker.get(k) not in (None, "", [], {}, False)}
    if not (out.get("filehash") and out.get("mediaKey")
            and (out.get("directPath") or out.get("deprecatedMms3Url"))):
        return {}
    if out.get("mimetype") not in STICKER_MIMETYPES:
        out["mimetype"] = LOTTIE_MIMETYPE if out.get("isLottie") else "image/webp"
    out.setdefault("id", out["filehash"])
    if "emojis" in out:
        out["emojis"] = emoji_list(out["emojis"])
    if "accessibilityLabel" in out:
        out["accessibilityLabel"] = accessibility_label(out["accessibilityLabel"])
    sound = _clean_sound(out.pop("stickerAudio", None))
    if sound:
        out["stickerAudio"] = sound
    return out


def clean_descriptors(items) -> list:
    """The usable descriptors of an engine's answer, each once (by filehash)."""
    seen, out = set(), []
    for item in items if isinstance(items, list) else []:
        d = clean_descriptor(item)
        if d and d["filehash"] not in seen:
            seen.add(d["filehash"])
            out.append(d)
    return out


# ── Sticker packs shared in a chat ──────────────────────────────────────────

def _pack_sticker(item) -> dict:
    if not isinstance(item, dict):
        return {}
    out = {}
    emojis = emoji_list(item.get("emojis"))
    if emojis:
        out["emojis"] = emojis
    label = accessibility_label(item.get("accessibilityLabel"))
    if label:
        out["accessibilityLabel"] = label
    for name in ("isAnimated", "isLottie"):
        if item.get(name):
            out[name] = True
    if item.get("audio") or item.get("stickerAudio"):
        out["hasSound"] = True
    return out


def sticker_pack_from_wpp(wpp_msg) -> dict:
    """The `stickerPackMessage` WinZapp keeps of a shared sticker pack: its
    name, author, description, caption and what each sticker shows."""
    if not isinstance(wpp_msg, dict):
        return {}
    stickers = wpp_msg.get("stickers") if isinstance(wpp_msg.get("stickers"), list) else []
    out = {
        "name": _text(wpp_msg.get("filename") or wpp_msg.get("name")
                      or wpp_msg.get("stickerPackName"))[:200],
        "publisher": _text(wpp_msg.get("stickerPackPublisher") or wpp_msg.get("publisher"))[:200],
        "description": _text(wpp_msg.get("description") or wpp_msg.get("packDescription"))[:1000],
        "caption": _text(wpp_msg.get("caption"))[:1000],
        "packId": _text(wpp_msg.get("stickerPackId"))[:200],
        "stickers": [_pack_sticker(s) for s in stickers[:MAX_STICKERS_PER_PACK]],
    }
    return {k: v for k, v in out.items() if v not in ("", None)}


def sticker_pack_title(pack, i18n) -> str:
    """A shared pack by its name and author alone."""
    pack = pack if isinstance(pack, dict) else {}
    title = i18n.t("sticker_pack")
    if _text(pack.get("name")):
        title = f"{title} {pack['name'].strip()}"
    if _text(pack.get("publisher")):
        title += ", " + i18n.t("sticker_pack_by").format(publisher=pack["publisher"].strip())
    return title


def sticker_pack_line(pack, i18n) -> str:
    """The message list's words for a stored `stickerPackMessage`."""
    pack = pack if isinstance(pack, dict) else {}
    parts = [sticker_pack_title(pack, i18n)]
    stickers = pack.get("stickers") if isinstance(pack.get("stickers"), list) else []
    if stickers:
        parts.append(i18n.t("sticker_pack_count").format(count=len(stickers)))
    if any(isinstance(s, dict) and s.get("hasSound") for s in stickers):
        parts.append(i18n.t("sticker_part_sound"))
    for name in ("caption", "description"):
        if _text(pack.get(name)):
            parts.append(pack[name].strip())
    return ", ".join(parts)


def pack_sticker_lines(pack, i18n) -> list:
    """One line per sticker of a shared pack, for "See the stickers"."""
    stickers = (pack or {}).get("stickers") if isinstance(pack, dict) else []
    lines = []
    for number, sticker in enumerate(stickers if isinstance(stickers, list) else [], 1):
        sticker = dict(sticker) if isinstance(sticker, dict) else {}
        if sticker.pop("hasSound", False):
            sticker["stickerAudio"] = {"directPath": "-"}
        lines.append(descriptor_line(sticker, number, i18n))
    return lines
