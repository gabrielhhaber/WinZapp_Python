"""The WhatsApp sticker store: the packs WhatsApp itself publishes.

WhatsApp Web reads them from a public catalogue
(`https://static.whatsapp.net/sticker`, WAWebFetchFirstPartyStickerPacksAction):
`cat=sticker_store_data&id=all` lists the packs, `cat=sticker_pack_data&id=<pack>`
gives one pack with its stickers. Every sticker there is already uploaded:
it comes with its filehash, key and path, so it is sent without uploading
anything, the same way on WPPConnect and on Neonize. That is why the client
reads the store itself instead of asking an engine.

`supplements[]=sound` asks for the stickers' sounds too (`audio-*` fields,
WAWebFirstPartyStickerSound); a pack with sounds yields stickers with sound.

Nothing personal goes in the request: the language and "default" as the
country, never the account's number. The pure functions are at the top
(tests/test_sticker_store.py); `fetch_*` do the HTTP.
"""
import base64
import json
import logging
import time
from urllib.parse import urlencode

from core.stickers import LOTTIE_MIMETYPE, clean_descriptor, emoji_list, accessibility_label

STORE_URL = "https://static.whatsapp.net/sticker"
TIMEOUT = 15
#: The whole list is about 100 KB: an answer above this is not the store's.
MAX_ANSWER_BYTES = 8 * 1024 * 1024
#: How long the pack list is kept, for the next openings of the picker.
PACKS_KEPT_SECONDS = 3600
_packs_kept = (None, 0.0, ())      # (language, when, packs): one list, never more


def _language(language) -> str:
    """WinZapp's 'pt-BR' as the store's 'pt'; 'en' when unknown."""
    code = str(language or "").replace("_", "-").split("-")[0].lower()
    return code if code.isalpha() and 1 < len(code) < 4 else "en"


def store_url(category, pack_id="all", language="en") -> str:
    params = [("lottie", "1"), ("supplements[]", "sound"),
              ("cat", category), ("id", pack_id), ("lg", _language(language))]
    if category == "sticker_store_data":
        params.append(("country", "default"))
    return f"{STORE_URL}?{urlencode(params)}"


def _number(value) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def _b64_len(value, size) -> bool:
    try:
        return len(base64.b64decode(value, validate=True)) == size
    except (TypeError, ValueError):
        return False


def parse_packs(data) -> list:
    """The store's pack list -> [{id, name, publisher, description, animated,
    lottie}]. Premium packs (WhatsApp Plus) are left out: they
    can only be sent by a subscriber, from the phone."""
    packs = []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict) or not str(item.get("sticker-pack-id") or "").strip():
            continue
        if _number(item.get("premium")) or _number(item.get("premium_sticker_count")):
            continue
        packs.append({
            "id": str(item["sticker-pack-id"]).strip(),
            "name": str(item.get("name") or "").strip(),
            "publisher": str(item.get("publisher") or "").strip(),
            "description": str(item.get("description") or "").strip(),
            "animated": item.get("animated") == 1,
            "lottie": item.get("lottie") == 1,
        })
    return packs


def _sound(item) -> dict:
    """A store sticker's sound as `stickerAudio`, or {} (WAWebFirstPartyStickerSound)."""
    path, key = item.get("audio-direct-path"), item.get("audio-media-key")
    filehash, enc = item.get("audio-file-hash"), item.get("audio-enc-file-hash")
    mime, size = item.get("audio-mimetype"), _number(item.get("audio-file-size"))
    if not (isinstance(path, str) and path and isinstance(mime, str) and mime and size):
        return {}
    if not (_b64_len(key, 32) and _b64_len(filehash, 32) and _b64_len(enc, 32)):
        return {}
    sound = {"directPath": path, "mediaKey": key, "filehash": filehash,
             "encFilehash": enc, "mimetype": mime, "size": size}
    if isinstance(item.get("audio-url"), str) and item["audio-url"]:
        sound["deprecatedMms3Url"] = item["audio-url"]
    return sound


def parse_pack(data, pack=None) -> list:
    """One pack's answer -> its stickers as descriptors."""
    first = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
    pack = pack if isinstance(pack, dict) else {}
    lottie = first.get("lottie") == 1 or bool(pack.get("lottie"))
    animated = first.get("animated") == 1 or bool(pack.get("animated"))
    out = []
    for item in first.get("stickers") if isinstance(first.get("stickers"), list) else []:
        if not isinstance(item, dict):
            continue
        mime = str(item.get("mimetype") or "")
        descriptor = {
            "filehash": item.get("file-hash"), "encFilehash": item.get("enc-file-hash"),
            "directPath": item.get("direct-path"), "mediaKey": item.get("media-key"),
            "deprecatedMms3Url": item.get("url"), "mimetype": mime,
            "width": _number(item.get("width")), "height": _number(item.get("height")),
            "size": _number(item.get("file-size")), "mediaKeyTimestamp": 0,
            "emojis": emoji_list(item.get("emojis")),
            "accessibilityLabel": accessibility_label(item.get("accessibility-text")),
            "isLottie": lottie or mime == LOTTIE_MIMETYPE,
            "isAnimated": animated,
            "packId": str(first.get("sticker-pack-id") or pack.get("id") or ""),
            "packName": str(first.get("name") or pack.get("name") or ""),
            "packPublisher": str(first.get("publisher") or pack.get("publisher") or ""),
            "stickerAudio": _sound(item),
        }
        cleaned = clean_descriptor(descriptor)
        if cleaned:
            out.append(cleaned)
    return out


def _get_json(url):
    import requests
    with requests.get(url, timeout=TIMEOUT, stream=True) as response:
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_content(65536):
            body += chunk
            if len(body) > MAX_ANSWER_BYTES:
                raise ValueError("sticker store answer too large")
    return json.loads(bytes(body))


def fetch_packs(language) -> list:
    """The store's packs; raises on a network or server failure."""
    global _packs_kept
    kept_language, when, kept = _packs_kept
    if kept and kept_language == _language(language) \
            and time.monotonic() - when < PACKS_KEPT_SECONDS:
        return list(kept)
    packs = parse_packs(_get_json(store_url("sticker_store_data", "all", language)))
    logging.info("[stickers] store lists %d pack(s)", len(packs))
    _packs_kept = (_language(language), time.monotonic(), tuple(packs))
    return packs


def fetch_pack(pack, language) -> list:
    """The stickers (descriptors) of one store pack; raises on failure."""
    return parse_pack(_get_json(store_url("sticker_pack_data", pack["id"], language)), pack)
