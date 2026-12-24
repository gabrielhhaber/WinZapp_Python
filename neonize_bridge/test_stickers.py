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


def _sent(id_, ts, path, filehash=HASH):
    return ("1@g.us", {"id": {"id": id_}, "t": ts, "type": "sticker", "fromMe": True,
                       "filehash": filehash}, _raw(_descriptor(directPath=path)))


def _recent_paths(db):
    return [d["directPath"] for d in stickers.recents_of(db.recent_stickers())]


def test_an_older_message_from_the_history_does_not_bring_its_old_link(tmp_path):
    db = Store(str(tmp_path / "bridge.db"))
    db.messages_in_batch([_sent("NEW", 20, "/v/fresh")])
    db.messages_in_batch([_sent("OLD", 10, "/v/expired")])
    assert _recent_paths(db) == ["/v/fresh"]
    db.messages_in_batch([_sent("NEW", 20, "/v/again")])      # the same message, renewed
    assert _recent_paths(db) == ["/v/again"]


def test_a_sticker_taken_out_of_the_recent_ones_stays_out_until_sent_again(tmp_path):
    import time
    db = Store(str(tmp_path / "bridge.db"))
    db.messages_in_batch([_sent("A", 10, "/v/a")])
    assert db.remove_recent_sticker(HASH) is True
    db.messages_in_batch([_sent("A", 10, "/v/a"), _sent("B", 15, "/v/b")])
    assert db.recent_stickers() == []
    db.messages_in_batch([_sent("C", int(time.time()) + 5, "/v/c")])
    assert _recent_paths(db) == ["/v/c"]


def test_the_recent_stickers_are_bounded_the_removed_ones_included(tmp_path, monkeypatch):
    import store
    monkeypatch.setattr(store, "RECENT_STICKERS_KEPT", 3)
    db = Store(str(tmp_path / "bridge.db"))
    for n in (4, 1, 3, 2, 5):
        db.messages_in_batch([_sent(f"M{n}", n, f"/v/{n}", f"h{n}")])
    assert [h for h, _ in db.recent_stickers()] == ["h5", "h4", "h3"]
    assert db._conn.execute("SELECT count(*) FROM recent_stickers").fetchone()[0] == 3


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


# ── what a favourite shows ───────────────────────────────────────────────────

def _message(id_, ts, filehash=HASH, **extra):
    return {"id": {"id": id_}, "t": ts, "type": "sticker", "fromMe": False,
            "filehash": filehash, **extra}


def test_the_store_remembers_what_every_sticker_shows(tmp_path):
    db = Store(str(tmp_path / "bridge.db"))
    db.message("1@g.us", _message("A", 1, emojis=["😀"], isAnimated=True), b"")
    db.message("1@g.us", _message("B", 2), b"")           # says nothing: forgets nothing
    db.message("1@g.us", {**_message("C", 3, "other", emojis=["🎉"]), "type": "image"}, b"")
    assert db.sticker_words([HASH, "other"]) == {HASH: {"emojis": ["😀"], "isAnimated": True}}


def test_the_remembered_words_are_bounded_oldest_first(tmp_path, monkeypatch):
    import store
    monkeypatch.setattr(store, "STICKER_WORDS_KEPT", 3)
    db = Store(str(tmp_path / "bridge.db"))
    for n in range(5):
        db.message("1@g.us", _message(f"M{n}", n, f"h{n}", emojis=["😀"]), b"")
    assert set(db.sticker_words([f"h{n}" for n in range(5)])) == {"h2", "h3", "h4"}


def test_an_older_message_does_not_change_what_a_sticker_shows(tmp_path):
    db = Store(str(tmp_path / "bridge.db"))
    db.message("1@g.us", _message("A", 5000, emojis=["😀"]), b"")
    db.message("1@g.us", _message("B", 10, emojis=["🎉"]), b"")
    assert db.sticker_words([HASH]) == {HASH: {"emojis": ["😀"]}}
    assert db._conn.execute("SELECT ts FROM sticker_words").fetchone()[0] == 5000


def test_words_fill_only_what_the_descriptor_does_not_say():
    words = {HASH: {"emojis": ["😀"], "isAnimated": True}}
    assert stickers.with_words(_descriptor(), words)["emojis"] == ["😀"]
    assert stickers.with_words(_descriptor(emojis=["🎉"]), words)["emojis"] == ["🎉"]
    assert stickers.with_words(_descriptor(), {}) == _descriptor()


def test_words_come_from_the_recent_stickers_kept_before_them(tmp_path):
    db = Store(str(tmp_path / "bridge.db"))
    db._conn.execute("INSERT INTO recent_stickers VALUES (?,?,?)",
                     (HASH, 1, _raw(_descriptor(emojis=["😀"]))))
    assert stickers.known_words(db, [HASH]) == {HASH: {"emojis": ["😀"]}}


# ── the send and favourite routes, over a fake client ────────────────────────

ANIMATED = b"RIFF\x00\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00\x02" + b"\x00" * 9
STILL = ANIMATED.replace(b"\x0a\x00\x00\x00\x02", b"\x0a\x00\x00\x00\x10")


class _Bridge:
    """The sticker routes wired to a session whose downloads answer `files`:
    bytes, or an exception to raise, in order (the last one repeats)."""

    def __init__(self, tmp_path, *files, sound=b"sound"):
        from types import SimpleNamespace as N
        self.sent, self.uploads, self.routes = [], [], {}
        files = list(files)

        def download_any(message):
            answer = sound if message.HasField("audioMessage") else (
                files.pop(0) if len(files) > 1 else files[0])
            if isinstance(answer, Exception):
                raise answer
            return answer

        def upload(data, kind):
            self.uploads.append(data)
            return N(url="https://mmg.whatsapp.net/new", DirectPath="/v/new.enc",
                     MediaKey=b"n" * 32, FileEncSHA256=b"N" * 32,
                     FileSHA256=b"h" * 32, FileLength=len(data))

        def send_message(destination, message):
            self.sent.append(message)
            return N(ID="3EB0SENT", Message=message)

        self.s = N(client=N(download_any=download_any, upload=upload,
                            send_message=send_message),
                   status="CONNECTED", db=Store(str(tmp_path / "bridge.db")),
                   folder=str(tmp_path))
        bridge = self

        class Router:
            def add_get(self, path, handler):
                bridge.routes[path.rsplit("stickers/", 1)[1]] = handler
            add_post = add_get
        from aiohttp import web
        stickers.register_routes(
            Router(), session=lambda req: self.s,
            ok=lambda **body: web.json_response(body),
            destination_of=lambda phone: N(Server="g.us"),
            store_sent=lambda s, d, r: web.json_response({"status": "success"}),
            announce_copy=lambda s, i: None, quoted_context=self.quoted_context)

    #: ids of the messages that can be quoted
    stored = ()

    def quoted_context(self, s, quoted, fallback=None):
        from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import ContextInfo
        return ContextInfo(stanzaID=quoted) if quoted in self.stored or fallback else None

    def post(self, route, body):
        import asyncio
        import json

        class Request:
            async def json(self):
                return body
        answer = asyncio.run(self.routes[route](Request()))
        return answer.status, json.loads(answer.body)

    def store(self, descriptor):
        self.s.db.message("1@g.us", _message("ABC", 5), _raw(descriptor))
        return "false_1@g.us_ABC_2@lid"


GONE = RuntimeError("download failed with status code 403")


def test_a_favourite_sent_keeps_the_words_and_the_animation(tmp_path):
    bridge = _Bridge(tmp_path, ANIMATED)
    bridge.s.db.keep_sticker_words(HASH, 1, {"emojis": ["😀"], "accessibilityLabel": "A cat"})
    status, _ = bridge.post("send", {"phone": "1@g.us", "sticker": _descriptor()})
    (message,) = bridge.sent
    assert status == 200 and bridge.uploads == []
    assert message.stickerMessage.emojis == "😀"
    assert message.stickerMessage.accessibilityLabel == "A cat"
    assert message.stickerMessage.isAnimated


def test_a_still_sticker_is_not_called_animated(tmp_path):
    bridge = _Bridge(tmp_path, STILL)
    bridge.post("send", {"phone": "1@g.us", "sticker": _descriptor()})
    assert not bridge.sent[0].stickerMessage.isAnimated


def test_a_sticker_whose_file_is_gone_is_refused_not_sent(tmp_path):
    bridge = _Bridge(tmp_path, GONE)
    status, body = bridge.post("send", {"phone": "1@g.us", "sticker": _descriptor()})
    assert (status, body["code"]) == (422, "sticker_not_sendable")
    assert bridge.sent == []


def test_a_sticker_whose_sound_is_gone_is_refused_not_sent_mute(tmp_path):
    bridge = _Bridge(tmp_path, STILL, sound=GONE)
    status, body = bridge.post("send", {"phone": "1@g.us",
                                        "sticker": _descriptor(stickerAudio=_sound())})
    assert (status, body["code"]) == (422, "sticker_not_sendable") and bridge.sent == []


def test_a_network_failure_is_not_said_to_be_a_missing_file(tmp_path):
    bridge = _Bridge(tmp_path, RuntimeError("i/o timeout"))
    status, body = bridge.post("send", {"phone": "1@g.us", "sticker": _descriptor()})
    assert (status, body["code"]) == (503, "sticker_send_failed") and bridge.sent == []


def test_an_expired_sticker_of_a_message_is_asked_to_the_phone_and_uploaded(
        tmp_path, monkeypatch):
    import media_retry
    asked = []

    async def from_phone(s, message, serialized, download, error):
        asked.append(serialized)
        return STILL
    monkeypatch.setattr(media_retry, "recover_async", from_phone)
    bridge = _Bridge(tmp_path, GONE)
    serialized = bridge.store(_descriptor(emojis=["😀"]))
    status, _ = bridge.post("send", {"phone": "1@g.us", "messageId": serialized})
    assert status == 200 and asked == [serialized] and bridge.uploads == [STILL]
    sent = bridge.sent[0].stickerMessage
    assert sent.directPath == "/v/new.enc" and sent.mediaKey == b"n" * 32
    assert sent.fileSHA256 == b"h" * 32 and sent.emojis == "😀"


@pytest.mark.parametrize("name,answer", [("MediaGone", (422, "sticker_not_sendable")),
                                         ("PhoneDidNotAnswer", (503, "sticker_send_failed"))])
def test_the_phone_without_the_file_or_silent_sends_nothing(tmp_path, monkeypatch, name, answer):
    import media_retry

    async def refuses(*_):
        raise getattr(media_retry, name)("404 not found: the phone no longer has this media"
                                         if name == "MediaGone" else "no answer")
    monkeypatch.setattr(media_retry, "recover_async", refuses)
    bridge = _Bridge(tmp_path, GONE)
    status, body = bridge.post("send", {"phone": "1@g.us",
                                        "messageId": bridge.store(_descriptor())})
    assert (status, body["code"]) == answer and bridge.sent == []


def test_favourites_are_listed_with_their_words_after_a_full_sync(tmp_path, monkeypatch):
    import asyncio
    import json

    import app_state_mirror
    monkeypatch.setattr(app_state_mirror, "supported", lambda: True)
    monkeypatch.setattr(app_state_mirror, "send", lambda s, c, m: [
        app_state_mirror.mirror_of(s).apply(c, i, v, r, value.SerializeToString())
        for i, v, value, r in m])
    bridge = _Bridge(tmp_path, STILL)
    asked = []
    monkeypatch.setattr(app_state_mirror, "ensure_seeded",
                        lambda s, c, name="": asked.append((c, name)) or True)
    status, _ = bridge.post("favorite", {"favorite": True,
                                         "sticker": _descriptor(emojis=["😀"], isAnimated=True)})
    assert status == 200
    answer = asyncio.run(bridge.routes["favorites"](None))
    (listed,) = json.loads(answer.body)["response"]
    assert listed["emojis"] == ["😀"] and listed["isAnimated"] is True
    assert asked == [("regular_low", "favoriteSticker")]


def test_a_reply_never_loses_its_quote_in_silence(tmp_path):
    bridge = _Bridge(tmp_path, STILL)
    body = {"phone": "1@g.us", "sticker": _descriptor(), "quotedMessageId": "Q"}
    status, answer = bridge.post("send", body)
    assert (status, answer["code"], answer["sendAttempted"]) == (
        500, "quoted_message_not_found", False)
    assert bridge.sent == []
    # the client's description is enough, and so is a stored message
    assert bridge.post("send", {**body, "quotedMessage": {"type": "chat", "body": "oi"}})[0] == 200
    bridge.stored = ("Q",)
    assert bridge.post("send", body)[0] == 200
    assert [m.stickerMessage.contextInfo.stanzaID for m in bridge.sent] == ["Q", "Q"]


@pytest.mark.parametrize("error,code", [
    ("timed out waiting for message send response", "sticker_unconfirmed"),
    ("websocket disconnected before info query returned response", "sticker_unconfirmed"),
    ("server returned error 479", "sticker_send_failed"),
    ("websocket not connected", "sticker_send_failed"),
    ("no active WASA root secret", "sticker_send_failed"),      # Muse, see muse.py
])
def test_a_send_nobody_knows_about_is_not_said_to_have_failed(tmp_path, error, code):
    bridge = _Bridge(tmp_path, STILL)

    def send_message(destination, message):
        raise RuntimeError(error)
    bridge.s.client.send_message = send_message
    status, answer = bridge.post("send", {"phone": "1@g.us", "sticker": _descriptor()})
    assert (status, answer["code"]) == (503, code)


def test_a_direct_path_is_a_path_and_a_url_is_a_url():
    url = "https://mmg.whatsapp.net/v/x"
    with pytest.raises(ValueError):
        stickers.sticker_message(_descriptor(directPath=url, deprecatedMms3Url=""))
    with pytest.raises(ValueError):
        stickers.sticker_message(_descriptor(directPath="", deprecatedMms3Url="/v/x"))
    both = stickers.sticker_message(_descriptor(directPath="/v/x", deprecatedMms3Url=url))
    assert (both.directPath, both.URL) == ("/v/x", url)


def test_a_favourite_whatsapp_took_is_told_as_done_even_if_its_words_are_lost(
        tmp_path, monkeypatch):
    import app_state_mirror
    monkeypatch.setattr(app_state_mirror, "send", lambda s, c, m: None)
    bridge = _Bridge(tmp_path, STILL)
    monkeypatch.setattr(bridge.s.db, "keep_sticker_words", lambda *a: 1 / 0)
    status, _ = bridge.post("favorite", {"favorite": True, "sticker": _descriptor()})
    assert status == 200
