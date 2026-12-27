"""Sticker packs stored before WinZapp knew the type.

A pack shared in a chat fell through to the text fallback of
WebSocketClient._normalize_wpp_message(): what was stored is a text message
whose text is the pack's thumbnail, thousands of base64 letters a screen reader
tries to read. The name, the author and the stickers were never kept.

`recognise()` runs where a message leaves the database (core/database.py), so
every list, preview and window gets a pack, without its details, instead of the
letters. The record keeps the original text under FLAG and the database is not
rewritten. `settle()` takes what the engine says about the message when its
conversation is opened (main_window/old_sticker_packs.py): the pack's details,
or that it really was a text, which then stays one. `settle_rows()` does the
same to the stored rows. The answer can come after the message was deleted for
everyone or edited: what is no longer an unread pack is left as it is.
"""
import re

#: on a recognised record: the {"messageType", "message"} it was stored with
FLAG = "_old_sticker_pack"
#: on a record the engine says is a text: never taken for a pack again
IS_TEXT = "_text_confirmed"

#: how JPEG, PNG and WebP start in base64
_PICTURES = ("/9j/", "iVBORw0KGgo", "UklGR")
#: shorter than this is no thumbnail
_MIN_CHARS = 200
_BASE64 = re.compile(r"[A-Za-z0-9+/]+={0,2}")


#: WhatsApp's own types of a message that is a text
_TEXT_TYPES = ("chat", "extendedText")


def _text_and_context(msg):
    content = msg.get("message")
    if not isinstance(content, dict):
        return "", None
    if msg.get("messageType") == "conversation":
        return content.get("conversation"), None
    if msg.get("messageType") == "extendedTextMessage":
        extended = content.get("extendedTextMessage")
        if isinstance(extended, dict):
            return extended.get("text"), extended.get("contextInfo")
    return "", None


def is_picture_text(text) -> bool:
    """Is this text nothing but a picture in base64?"""
    return (isinstance(text, str) and text.startswith(_PICTURES)
            and len(text) >= _MIN_CHARS and _BASE64.fullmatch(text) is not None)


def confirm_text(msg, raw_type) -> None:
    """Marks a message just received that WhatsApp says is a text, though it
    holds nothing but a picture in base64."""
    if raw_type in _TEXT_TYPES and is_picture_text(_text_and_context(msg)[0]):
        msg[IS_TEXT] = True


def recognise(msg):
    """`msg` (a record just read, changed in place) as a sticker pack when its
    text is a picture; any other is returned as it is."""
    if not isinstance(msg, dict) or msg.get(IS_TEXT):
        return msg
    text, context = _text_and_context(msg)
    if is_picture_text(text):
        msg[FLAG] = {"messageType": msg["messageType"], "message": msg["message"]}
        msg["messageType"] = "stickerPackMessage"
        msg["message"] = {"stickerPackMessage": {"contextInfo": context} if context else {}}
    return msg


def waiting(records) -> list:
    """The recognised packs among `records` whose details were not read yet."""
    return [r for r in records or () if isinstance(r, dict) and r.get(FLAG)
            and r.get("messageType") == "stickerPackMessage"]


def settle(existing, raw_type, fetched) -> bool:
    """Puts what the engine says of a recognised pack into its record; True when
    it changed and has to be saved. `raw_type` is WhatsApp's own type of the
    message, `fetched` the normalized one."""
    original = existing.get(FLAG)
    if not original:
        return False
    if existing.get("messageType") != "stickerPackMessage":
        # deleted for everyone or edited meanwhile: the old text goes with it
        del existing[FLAG]
        return False
    if raw_type == "sticker-pack" and fetched.get("messageType") == "stickerPackMessage":
        pack = dict((fetched.get("message") or {}).get("stickerPackMessage") or {})
        context = (existing["message"].get("stickerPackMessage") or {}).get("contextInfo")
        if context:
            pack.setdefault("contextInfo", context)
        existing["message"] = {"stickerPackMessage": pack}
    elif raw_type in _TEXT_TYPES:
        existing.update(original)
        existing[IS_TEXT] = True
    else:
        return False
    del existing[FLAG]
    return True


async def settle_rows(db, conn, remote_jids, found) -> int:
    """`settle()` on the stored rows, `found` being {message id: (raw_type,
    fetched)}. Under the caller's write lock. Each row is read again and only
    updated: one that was deleted, revoked or edited since is not written over,
    and none is inserted."""
    written = 0
    for message_id, answer in found.items():
        for remote_jid in remote_jids:
            stored = await db._stored_message(conn, remote_jid, message_id)
            if stored is None or not settle(recognise(stored), *answer):
                continue
            await conn.execute(
                "UPDATE messages SET message_json=?, message_type=? "
                "WHERE remote_jid=? AND message_id=?",
                (db._encrypt_json(stored), stored.get("messageType", ""),
                 remote_jid, message_id))
            written += 1
    return written
