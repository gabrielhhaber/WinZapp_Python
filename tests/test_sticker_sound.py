"""A sticker with sound keeps its sound record and is told apart in the list."""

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
