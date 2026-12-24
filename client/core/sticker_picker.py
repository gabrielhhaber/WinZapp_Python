"""What the sticker picker (ui/dialogs/sticker_picker.py) shows, without wx.

The picker lists stickers from one *source* at a time: the favourite stickers,
the recent ones (both kept by WhatsApp, read through the engine's
/stickers/ routes, main_window/sticker_api.py) or one pack of WhatsApp's sticker
store (core/sticker_store.py). A sticker is a descriptor (core/stickers.py).
"""

from core.stickers import clean_descriptors, descriptor_line

FAVORITES = "favorites"
RECENT = "recent"
FIXED_SOURCES = (FAVORITES, RECENT)


def pack_label(pack, i18n) -> str:
    """A store pack as the source list shows it: its name, then its author."""
    pack = pack if isinstance(pack, dict) else {}
    name = str(pack.get("name") or "").strip() or i18n.t("sticker_pack")
    publisher = str(pack.get("publisher") or "").strip()
    parts = [name]
    if publisher:
        parts.append(i18n.t("sticker_pack_by").format(publisher=publisher))
    if pack.get("animated") or pack.get("lottie"):
        parts.append(i18n.t("sticker_pack_part_animated"))
    return ", ".join(parts)


def source_labels(packs, i18n) -> list:
    """The rows of the source list: favourites, recent, then each store pack."""
    labels = [i18n.t("sticker_favorites"), i18n.t("sticker_recent")]
    labels.extend(pack_label(p, i18n) for p in packs or ())
    return labels


def source_at(index, packs):
    """The source of row `index`: FAVORITES, RECENT, a pack dict, or None."""
    if not isinstance(index, int) or index < 0:
        return None
    if index < len(FIXED_SOURCES):
        return FIXED_SOURCES[index]
    packs = list(packs or ())
    index -= len(FIXED_SOURCES)
    return packs[index] if index < len(packs) else None


def source_key(source) -> str:
    """A stable key for a source, to keep what each one loaded."""
    if isinstance(source, dict):
        return "pack:" + str(source.get("id") or "")
    return str(source or "")


def sticker_rows(stickers, i18n) -> list:
    """One row per sticker, numbered from 1."""
    return [descriptor_line(s, n, i18n) for n, s in enumerate(stickers or (), 1)]


def row_to_select(stickers, filehash, index) -> int:
    """The row to select in a list written again: the same sticker, wherever it
    went; when it is gone, the one now in its place."""
    stickers = list(stickers or ())
    for row, sticker in enumerate(stickers):
        if filehash and sticker.get("filehash") == filehash:
            return row
    return max(0, min(index, len(stickers) - 1))


def favorite_hashes(favorites) -> set:
    return {s.get("filehash") for s in favorites or () if isinstance(s, dict) and s.get("filehash")}


def is_favorite(sticker, hashes) -> bool:
    return bool(isinstance(sticker, dict) and sticker.get("filehash") in (hashes or ()))


def with_favorite(favorites, sticker, favorite) -> list:
    """The favourites after (un)favouriting `sticker`: a new one first, as
    WhatsApp shows it; a removed one gone."""
    filehash = (sticker or {}).get("filehash")
    kept = [s for s in favorites or () if s.get("filehash") != filehash]
    return [sticker] + kept if favorite and filehash else kept


def without(stickers, filehash) -> list:
    return [s for s in stickers or () if s.get("filehash") != filehash]


def answer_list(body) -> list:
    """The `response` list of a /stickers/ route's answer, cleaned; ValueError
    when the answer is not a success."""
    if not isinstance(body, dict) or body.get("status") != "success":
        raise ValueError("invalid stickers response")
    raw = body.get("response")
    if not isinstance(raw, list):
        raise ValueError("invalid stickers response")
    return clean_descriptors(raw)


#: a send that may have gone out: sending it again could make two
UNCONFIRMED = "sticker_unconfirmed"
#: The answer codes the /stickers/ routes give, and what WinZapp says for each.
ERROR_KEYS = {
    UNCONFIRMED: "send_not_confirmed_error",
    "quoted_message_not_found": "sticker_error_quote_missing",
    "sticker_not_sendable": "sticker_error_not_sendable",
    "sticker_message_not_found": "sticker_error_not_found",
    "stickers_unavailable": "sticker_error_unavailable",
}


def error_key(code, fallback) -> str:
    return ERROR_KEYS.get(str(code or ""), fallback)
