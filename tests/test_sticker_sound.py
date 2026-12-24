"""A sticker with sound keeps its sound record and is told apart in the list."""

import pytest

from core.notification_manager import format_notification_body
from core.stickers import kind_key
from core.sticker_sound import has_sound, sticker_audio_from_wpp


def test_the_sound_record_is_trimmed_to_what_is_needed_to_download_it():
    wpp = {"type": "sticker", "stickerAudio": {
        "directPath": "/v/t62/sound", "mediaKey": "a2V5", "mimetype": "audio/ogg; codecs=opus",
        "duration": 3, "size": 4096, "junk": "dropped", "filehash": ""}}
    assert sticker_audio_from_wpp(wpp) == {
        "directPath": "/v/t62/sound", "mediaKey": "a2V5", "mimetype": "audio/ogg; codecs=opus",
        "duration": 3, "size": 4096}


def test_an_ordinary_sticker_or_an_unusable_record_has_no_sound():
    assert sticker_audio_from_wpp({"type": "sticker"}) == {}
    assert sticker_audio_from_wpp({"stickerAudio": None}) == {}
    assert sticker_audio_from_wpp({"stickerAudio": {"duration": 3}}) == {}
    assert sticker_audio_from_wpp(None) == {}


def test_has_sound_reads_the_stored_sticker_message():
    assert has_sound({"stickerAudio": {"directPath": "/x"}})
    assert not has_sound({"url": "u"})
    assert not has_sound(None)


from core.sticker_sound import looks_like_sound, sound_as_audio_message


def _sticker_row(sound=True):
    sticker = {"url": "u", "mimetype": "image/webp", "mediaKey": "cGljdHVyZQ=="}
    if sound:
        sticker["stickerAudio"] = {"directPath": "/v/t62/sound", "mediaKey": "c291bmQ=",
                                   "mimetype": "audio/ogg; codecs=opus", "duration": 4, "size": 2048}
    return {"key": {"id": "S1", "remoteJid": "1@g.us"}, "messageType": "stickerMessage",
            "message": {"stickerMessage": sticker}}


def test_a_sticker_with_sound_is_seen_as_an_audio_message_with_the_sounds_own_keys():
    row = _sticker_row()
    audio = sound_as_audio_message(row)
    assert audio["messageType"] == "audioMessage" and audio["soundSticker"] is True
    assert audio["key"] == row["key"]                      # the same id: its file is the sticker's
    inner = audio["message"]["audioMessage"]
    assert inner["directPath"] == "/v/t62/sound" and inner["mediaKey"] == "c291bmQ="
    assert inner["seconds"] == 4 and inner["mimetype"] == "audio/ogg; codecs=opus"
    assert row["messageType"] == "stickerMessage"          # the stored row is untouched


def test_a_sticker_without_sound_is_not_an_audio_message():
    assert sound_as_audio_message(_sticker_row(sound=False)) == {}
    assert sound_as_audio_message({}) == {}
    assert sound_as_audio_message(None) == {}


def test_only_a_real_sound_is_kept_never_the_stickers_picture():
    assert looks_like_sound(b"OggS" + b"\0" * 40)
    assert looks_like_sound(b"\0\0\0\x20ftypM4A " + b"\0" * 40)
    assert looks_like_sound(b"ID3\x03" + b"\0" * 40)
    assert not looks_like_sound(b"RIFF\x10\0\0\0WEBPVP8 " + b"\0" * 40)   # the sticker picture
    assert not looks_like_sound(b"OggS" + b"\0" * 1_000_000)             # over WhatsApp's cap
    assert not looks_like_sound(b"")
    assert not looks_like_sound("OggS")


def test_a_download_that_is_not_a_sound_is_not_saved_for_a_sound_sticker(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from main_window import media
    monkeypatch.setattr(media, "data_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    monkeypatch.setattr(media, "encrypt", lambda data, key: data)
    (tmp_path / "voice_messages").mkdir()
    stub = SimpleNamespace(key=b"k")
    save = media.MediaMixin.save_audio_locally
    row = sound_as_audio_message(_sticker_row())
    picture = b"RIFF\x10\0\0\0WEBPVP8 " + b"\0" * 40
    assert save(stub, row, picture) is False
    assert not (tmp_path / "voice_messages" / "S1.msv").exists()
    assert save(stub, row, b"OggS" + b"\0" * 40) is True
    assert (tmp_path / "voice_messages" / "S1.msv").exists()


def test_a_sound_declared_bigger_than_the_cap_or_with_a_bad_size_is_not_played():
    big = _sticker_row()
    big["message"]["stickerMessage"]["stickerAudio"]["size"] = 5_000_000
    assert sound_as_audio_message(big) == {}
    bad = _sticker_row()
    bad["message"]["stickerMessage"]["stickerAudio"]["duration"] = "soon"
    assert sound_as_audio_message(bad) == {}


class _I18n:
    def t(self, key):
        return key


@pytest.mark.parametrize("sticker, key", [
    ({"stickerAudio": {"directPath": "/x"}}, "sticker_with_sound"),
    ({}, "sticker"),
])
def test_the_notification_names_the_sticker(sticker, key):
    assert kind_key(sticker) == key
    msg = {"messageType": "stickerMessage", "message": {"stickerMessage": sticker}}
    assert format_notification_body(msg, None, _I18n()) == key
