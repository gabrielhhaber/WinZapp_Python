"""The bridge's sticker routes: descriptors, the message a send builds, and the
favourite stickers app state entry (stickers.py)."""
import base64

import pytest

import stickers
from store import Store, recent_sticker_rows

HASH = base64.b64encode(b"h" * 32).decode()
ENC = base64.b64encode(b"e" * 32).decode()
KEY = base64.b64encode(b"k" * 32).decode()
SOUND_KEY = base64.b64encode(b"s" * 32).decode()


def _descriptor(**extra):
    out = {"id": HASH, "filehash": HASH, "encFilehash": ENC, "mediaKey": KEY,
           "directPath": "/v/t62.15575-24/sticker.enc", "mimetype": "image/webp",
           "width": 512, "height": 512, "size": 12345, "mediaKeyTimestamp": 1700000000}
    out.update(extra)
    return out


def _sound():
    return {"directPath": "/v/t62.7114-24/sound.enc", "mediaKey": SOUND_KEY,
            "filehash": HASH, "encFilehash": ENC, "size": 4000, "duration": 3,
            "mimetype": "audio/ogg; codecs=opus"}


def test_a_descriptor_becomes_the_sticker_on_the_server():
    sticker = stickers.sticker_message(_descriptor(emojis=["😀", "🎉"],
                                                   accessibilityLabel="A cat"))
    assert sticker.fileSHA256 == b"h" * 32
    assert sticker.fileEncSHA256 == b"e" * 32
    assert sticker.mediaKey == b"k" * 32
    assert sticker.directPath == "/v/t62.15575-24/sticker.enc"
    assert sticker.mimetype == "image/webp"
    assert sticker.fileLength == 12345
    assert sticker.emojis == "😀 🎉"
    assert sticker.accessibilityLabel == "A cat"
    assert sticker.stickerSentTS > 0
    assert not sticker.HasField("audioMessage")


def test_a_lottie_sticker_is_animated_and_wrapped():
    sticker = stickers.sticker_message(_descriptor(mimetype=stickers.LOTTIE_MIMETYPE))
    assert sticker.isLottie and sticker.isAnimated
    assert sticker.mimetype == stickers.LOTTIE_MIMETYPE
    message = stickers.wrapped(sticker)
    assert message.HasField("lottieStickerMessage")
    assert message.lottieStickerMessage.message.HasField("stickerMessage")


def test_a_sticker_with_a_sound_goes_inside_audio_sticker_message():
    sticker = stickers.sticker_message(_descriptor(stickerAudio=_sound()))
    assert sticker.audioMessage.mediaKey == b"s" * 32
    assert sticker.audioMessage.seconds == 3
    message = stickers.wrapped(sticker)
    assert message.HasField("audioStickerMessage")
    inner = message.audioStickerMessage.message.stickerMessage
    assert inner.audioMessage.directPath == "/v/t62.7114-24/sound.enc"


def test_a_plain_sticker_is_not_wrapped_and_takes_the_quote():
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import ContextInfo
    message = stickers.wrapped(stickers.sticker_message(_descriptor()),
                               ContextInfo(stanzaID="ABC"))
    assert message.HasField("stickerMessage")
    assert message.stickerMessage.contextInfo.stanzaID == "ABC"


@pytest.mark.parametrize("change", [
    {"directPath": "", "deprecatedMms3Url": ""},
    {"directPath": "relative/path"},
    {"mediaKey": "not base64!"},
    {"filehash": None, "id": None},
])
def test_a_descriptor_without_what_a_send_needs_is_refused(change):
    with pytest.raises(ValueError):
        stickers.sticker_message(_descriptor(**change))


def test_a_received_sticker_becomes_a_descriptor_again():
    sticker = stickers.sticker_message(_descriptor(emojis=["😀"], isAvatar=True,
                                                   stickerAudio=_sound()))
    back = stickers.descriptor_of(sticker)
    assert back["filehash"] == HASH and back["mediaKey"] == KEY
    assert back["emojis"] == ["😀"]
    assert back["isAvatar"] is True
    assert back["stickerAudio"]["mediaKey"] == SOUND_KEY
    assert back["stickerAudio"]["duration"] == 3


def test_a_sticker_without_keys_has_no_descriptor():
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import StickerMessage
    assert stickers.descriptor_of(StickerMessage(mimetype="image/webp")) == {}


def test_favorite_entry_keeps_the_sound_in_field_14():
    value = stickers.favorite_value(_descriptor(stickerAudio=_sound()), True,
                                    1700000000000, device=3)
    assert value.stickerAction.isFavorite
    assert value.stickerAction.deviceIDHint == 3
    back = stickers.favorite_from_entry([stickers.FAVORITE_INDEX, HASH],
                                        value.SerializeToString())
    assert back["filehash"] == HASH and back["mediaKey"] == KEY
    assert back["mediaKeyTimestamp"] == 1700000000
    assert back["stickerAudio"]["mediaKey"] == SOUND_KEY


def test_an_unfavorited_entry_is_not_listed():
    value = stickers.favorite_value(_descriptor(), False, 1700000000000)
    assert not value.stickerAction.isFavorite
    assert stickers.favorite_from_entry([stickers.FAVORITE_INDEX, HASH],
                                        value.SerializeToString()) == {}
    assert stickers.favorite_from_entry(["favoriteSticker"], b"") == {}


def test_favorite_mutation_is_indexed_by_the_file_hash():
    index, version, value, remove = stickers.favorite_mutation(_descriptor(), True, 1)
    assert index == [stickers.FAVORITE_INDEX, HASH]
    assert version == stickers.FAVORITE_VERSION
    assert remove is False and value.stickerAction.isFavorite


def test_favorites_are_listed_newest_first():
    old = stickers.favorite_value(_descriptor(), True, 1000 * 1000)
    other = base64.b64encode(b"o" * 32).decode()
    new = stickers.favorite_value(_descriptor(id=other, filehash=other), True, 9000 * 1000)
    rows = stickers.favorites_of([
        ([stickers.FAVORITE_INDEX, HASH], 7, old.SerializeToString()),
        ([stickers.FAVORITE_INDEX, other], 7, new.SerializeToString())])
    assert [d["filehash"] for d in rows] == [other, HASH]


def test_message_id_of_takes_the_id_from_a_serialized_id():
    assert stickers.message_id_of("true_123@c.us_3EB0ABC") == "3EB0ABC"
    assert stickers.message_id_of("false_1@g.us_ABC_2@lid") == "ABC"
    with pytest.raises(ValueError):
        stickers.message_id_of("ABC")


def _raw(descriptor):
    return stickers.wrapped(stickers.sticker_message(descriptor)).SerializeToString()


def test_the_store_keeps_the_stickers_this_account_sent(tmp_path):
    db = Store(str(tmp_path / "bridge.db"))
    other = base64.b64encode(b"o" * 32).decode()
    mine = {"id": {"id": "A"}, "t": 10, "type": "sticker", "fromMe": True, "filehash": HASH}
    again = {"id": {"id": "B"}, "t": 20, "type": "sticker", "fromMe": True, "filehash": HASH}
    second = {"id": {"id": "C"}, "t": 15, "type": "sticker", "fromMe": True, "filehash": other}
    theirs = {"id": {"id": "D"}, "t": 30, "type": "sticker", "fromMe": False,
              "filehash": base64.b64encode(b"t" * 32).decode()}
    raw = _raw(_descriptor())
    db.messages_in_batch([("1@s.whatsapp.net", mine, raw), ("1@s.whatsapp.net", theirs, raw),
                          ("1@s.whatsapp.net", second, _raw(_descriptor(id=other, filehash=other)))])
    db.message("1@s.whatsapp.net", again, raw)
    rows = db.recent_stickers()
    assert [h for h, _ in rows] == [HASH, other]
    assert [d["filehash"] for d in stickers.recents_of(rows)] == [HASH, other]
    assert db.remove_recent_sticker(HASH) is True
    assert db.remove_recent_sticker(HASH) is False
    assert [h for h, _ in db.recent_stickers()] == [other]


def test_recent_sticker_rows_skips_what_is_not_a_sent_sticker():
    raw = b"x"
    rows = [("c", {"type": "sticker", "fromMe": True, "filehash": HASH, "t": 5}, raw),
            ("c", {"type": "sticker", "fromMe": True, "filehash": HASH, "t": 5}),
            ("c", {"type": "image", "fromMe": True, "filehash": HASH, "t": 5}, raw),
            ("c", {"type": "sticker", "fromMe": True, "t": 5}, raw)]
    assert recent_sticker_rows(rows) == [(HASH, 5, raw)]


def test_stored_sticker_reads_a_wrapped_media_record():
    sticker = stickers.stored_sticker(_raw(_descriptor(stickerAudio=_sound())))
    assert sticker is not None and sticker.audioMessage.seconds == 3
    assert stickers.stored_sticker(None) is None
    assert stickers.stored_sticker(b"\xff\xff") is None


def test_the_send_route_takes_a_recipient_given_as_a_list():
    import asyncio

    routes, seen = {}, []

    class Router:
        def add_get(self, path, handler):
            routes[path] = handler

        add_post = add_get

    class Session:
        client = None
        status = "DISCONNECTED"

    class Request:
        async def json(self):
            return {"phone": ["1203@g.us"], "sticker": _descriptor()}

    stickers.register_routes(Router(), session=lambda req: Session(), ok=None,
                             destination_of=lambda phone: seen.append(phone) or object(),
                             store_sent=None, announce_copy=None, quoted_context=None)
    send = next(h for p, h in routes.items() if p.endswith("send"))
    asyncio.run(send(Request()))
    assert seen == [["1203@g.us"]]
