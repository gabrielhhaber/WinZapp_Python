"""The WhatsApp sticker store read by the client (core/sticker_store.py)."""

import base64
from urllib.parse import parse_qsl, urlsplit

import pytest

from core import sticker_store
from core.sticker_store import parse_pack, parse_packs, store_url

KEY32 = base64.b64encode(b"k" * 32).decode()


def test_the_store_is_asked_in_the_users_language_and_never_with_their_number():
    url = store_url("sticker_store_data", "all", "pt-BR")
    query = dict(parse_qsl(urlsplit(url).query))
    assert url.startswith("https://static.whatsapp.net/sticker?")
    assert query == {"lottie": "1", "supplements[]": "sound", "cat": "sticker_store_data",
                     "id": "all", "lg": "pt", "country": "default"}
    pack = dict(parse_qsl(urlsplit(store_url("sticker_pack_data", "Cats & Dogs", "")).query))
    assert pack["id"] == "Cats & Dogs" and pack["lg"] == "en" and "country" not in pack


def test_the_pack_list_leaves_premium_packs_out():
    data = [{"sticker-pack-id": "Grumpy", "name": "Grumpy", "publisher": "WhatsApp",
             "lottie": 1, "animated": 0, "file-size": "303735"},
            {"sticker-pack-id": "Gold", "name": "Gold", "premium_sticker_count": 4},
            {"name": "no id"}, "junk"]
    assert parse_packs(data) == [{"id": "Grumpy", "name": "Grumpy", "publisher": "WhatsApp",
                                  "description": "", "animated": False, "lottie": True}]
    assert parse_packs({"error": 1}) == []


def _store_sticker(**extra):
    item = {"media-key": KEY32, "file-hash": "FH", "enc-file-hash": "EF",
            "direct-path": "/v/t61/x", "url": "https://mmg/x.enc", "file-size": 190442,
            "mimetype": "image/webp", "height": 512, "width": 512,
            "emojis": ["🥇", "😁"], "accessibility-text": ["Gold", "medal"]}
    item.update(extra)
    return item


def test_a_pack_gives_ready_to_send_descriptors():
    data = [{"sticker-pack-id": "Baby", "name": "Baby Olympics", "publisher": "WhatsApp",
             "lottie": 0, "animated": 1, "stickers": [_store_sticker(), {"file-hash": "no key"}]}]
    [sticker] = parse_pack(data)
    assert sticker["filehash"] == "FH" and sticker["mediaKey"] == KEY32
    assert sticker["directPath"] == "/v/t61/x" and sticker["size"] == 190442
    assert sticker["emojis"] == ["🥇", "😁"] and sticker["accessibilityLabel"] == "Gold medal"
    assert sticker["isAnimated"] is True and "isLottie" not in sticker
    assert sticker["packName"] == "Baby Olympics" and "stickerAudio" not in sticker


def test_a_store_sticker_with_sound_brings_its_sound():
    sound = {"audio-direct-path": "/v/t62/s", "audio-media-key": KEY32,
             "audio-file-hash": KEY32, "audio-enc-file-hash": KEY32,
             "audio-mimetype": "audio/ogg; codecs=opus", "audio-file-size": "4096"}
    [sticker] = parse_pack([{"stickers": [_store_sticker(**sound)]}], {"id": "P", "lottie": True})
    assert sticker["stickerAudio"] == {"directPath": "/v/t62/s", "mediaKey": KEY32,
                                       "filehash": KEY32, "encFilehash": KEY32,
                                       "mimetype": "audio/ogg; codecs=opus", "size": 4096}
    assert sticker["isLottie"] is True and sticker["packId"] == "P"
    bad = dict(sound, **{"audio-media-key": "c2hvcnQ="})
    [plain] = parse_pack([{"stickers": [_store_sticker(**bad)]}])
    assert "stickerAudio" not in plain


def test_a_broken_answer_has_no_stickers():
    assert parse_pack(None) == []
    assert parse_pack([{"stickers": "x"}]) == []


class _Web:
    """requests.get, answering `body` in pieces."""

    def __init__(self, monkeypatch, body):
        import requests
        self.urls, self.body, self.read = [], body, 0
        monkeypatch.setattr(requests, "get", self.get)
        monkeypatch.setattr(sticker_store, "_packs_kept", (None, 0.0, ()))

    def get(self, url, timeout, stream):
        self.urls.append(url)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        for start in range(0, len(self.body), size):
            self.read += size
            yield self.body[start:start + size]


def test_the_pack_list_is_kept_for_the_next_opening(monkeypatch):
    web = _Web(monkeypatch, b'[{"sticker-pack-id": "P", "name": "Cats"}]')
    clock = [1000.0]
    monkeypatch.setattr(sticker_store.time, "monotonic", lambda: clock[0])
    first = sticker_store.fetch_packs("pt-BR")
    first.append("changed by the caller")
    assert [p["id"] for p in sticker_store.fetch_packs("pt-PT")] == ["P"]
    assert len(web.urls) == 1
    sticker_store.fetch_packs("es-ES")
    clock[0] += sticker_store.PACKS_KEPT_SECONDS + 1
    sticker_store.fetch_packs("es-ES")
    assert len(web.urls) == 3


def test_an_answer_too_large_is_given_up_before_it_is_all_read(monkeypatch):
    monkeypatch.setattr(sticker_store, "MAX_ANSWER_BYTES", 100_000)
    web = _Web(monkeypatch, b" " * 1_000_000)
    with pytest.raises(ValueError):
        sticker_store.fetch_packs("en")
    assert web.read < 200_000
