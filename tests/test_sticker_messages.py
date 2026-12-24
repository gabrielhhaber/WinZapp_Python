"""A received sticker keeps what it shows, and a shared sticker pack is a
message of its own (core/websocket_client.py + core/stickers.py)."""

from core.notification_manager import format_notification_body
from core.websocket_client import WebSocketClient

PEER = "5511999999999@c.us"


class _Normalizer:
    _normalize_wpp_message = WebSocketClient._normalize_wpp_message
    _clean_jid = WebSocketClient._clean_jid


class _I18n:
    def t(self, key):
        return {"sticker_pack": "sticker pack", "sticker_pack_by": "by {publisher}",
                "sticker_pack_count": "stickers: {count}"}.get(key, key)


def _raw(**extra):
    raw = {"id": f"false_{PEER}_ST1", "t": 1790000000, "timestamp": 1790000000,
           "from": PEER, "to": "1@c.us", "fromMe": False, "chatId": {"_serialized": PEER}}
    raw.update(extra)
    return raw


def test_a_received_sticker_keeps_its_flags_emojis_label_and_reaction():
    out = _Normalizer()._normalize_wpp_message(_raw(
        type="sticker", mimetype="image/webp", isAnimated=True, emojis=["😂"],
        accessibilityLabel="Cat laughing", associationType="STICKER_ANNOTATION",
        parentMsgKey={"_serialized": f"true_{PEER}_PARENT"}))
    sticker = out["message"]["stickerMessage"]
    assert out["messageType"] == "stickerMessage"
    assert sticker["isAnimated"] is True and sticker["emojis"] == ["😂"]
    assert sticker["accessibilityLabel"] == "Cat laughing"
    assert sticker["reactionTo"] == f"true_{PEER}_PARENT"


def test_a_shared_sticker_pack_is_a_pack_message_not_its_thumbnail_as_text():
    out = _Normalizer()._normalize_wpp_message(_raw(
        type="sticker-pack", body="/9j/4AAQSkZJRgABAQ", filename="Cats",
        stickerPackPublisher="Ana", stickers=[{"emojis": ["😺"]}, {"emojis": []}]))
    assert out["messageType"] == "stickerPackMessage"
    pack = out["message"]["stickerPackMessage"]
    assert pack["name"] == "Cats" and len(pack["stickers"]) == 2
    assert format_notification_body(out, None, _I18n()) == "sticker pack Cats, by Ana, stickers: 2"
