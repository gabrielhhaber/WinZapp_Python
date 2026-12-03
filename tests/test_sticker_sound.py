"""A sticker with sound keeps its sound record and is told apart in the list."""

import pytest

from core.notification_manager import format_notification_body
from core.sticker_sound import has_sound, label_key, sticker_audio_from_wpp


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


class _I18n:
    def t(self, key):
        return key


@pytest.mark.parametrize("sticker, key", [
    ({"stickerAudio": {"directPath": "/x"}}, "sticker_with_sound"),
    ({}, "sticker"),
])
def test_the_notification_names_the_sticker(sticker, key):
    assert label_key(sticker) == key
    msg = {"messageType": "stickerMessage", "message": {"stickerMessage": sticker}}
    assert format_notification_body(msg, None, _I18n()) == key
