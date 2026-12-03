"""A sticker with sound keeps its sound record and is told apart in the list."""

import pytest

from core import media_cleanup, sticker_sound
from core.notification_manager import format_notification_body
from core.utils import prune_message_record
from main_window.message_actions import MessageActionsMixin
from ui.conversation_panel import audio_playback
from ui.conversations import ConversationsPanel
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


OGG = b"OggS" + b"x" * 60
SOUND = {"directPath": "/v/t62/sound", "deprecatedMms3Url": "https://mmg.whatsapp.net/v/t62/sound",
         "mediaKey": "a2V5", "mimetype": "audio/ogg; codecs=opus", "duration": 3, "size": 64}


def _sticker(sound=SOUND):
    content = {"url": "picture"}
    if sound:
        content["stickerAudio"] = dict(sound)
    return {"key": {"remoteJid": "777@lid", "fromMe": False, "id": "3EB0EEEEEEEEEEEEEEEE"},
            "messageType": "stickerMessage", "message": {"stickerMessage": content}}


def test_the_stored_record_still_describes_the_download():
    stored = _sticker()
    prune_message_record(stored)
    request = sticker_sound.download_request(stored)
    assert request["messageType"] == "audioMessage" and request["stickerSound"] is True
    assert request["key"] == stored["key"]
    assert request["message"]["audioMessage"] == {
        "directPath": SOUND["directPath"], "mediaKey": "a2V5", "url": SOUND["deprecatedMms3Url"],
        "mimetype": SOUND["mimetype"], "fileLength": 64}
    assert sticker_sound.seconds(stored) == 3


@pytest.mark.parametrize("data, ok", [
    (OGG, True),
    (b"\x00\x00\x00\x18ftypM4A " + b"x" * 20, True),
    (b"RIFF\x00\x00\x00\x00WEBP", False),
    (b"", False),
    (b"OggS" + b"x" * sticker_sound.MAX_BYTES, False),
], ids=["ogg", "mp4", "picture", "empty", "too-big"])
def test_only_a_sound_is_accepted(data, ok):
    assert sticker_sound.is_sound(data) is ok


class _Window:
    _wa_connected = True

    def __init__(self, data):
        self.data, self.saved = data, []

    def is_media_cleaned(self, msg_id):
        return False

    def fetch_media_bytes(self, request, timeout=60):
        return self.data

    def save_audio_locally(self, msg, data):
        self.saved.append(data)
        return True


@pytest.mark.parametrize("data, saved", [(OGG, [OGG]), (b"RIFF....WEBP", [])])
def test_the_download_saves_the_sound_and_never_the_picture(monkeypatch, data, saved):
    monkeypatch.setattr(sticker_sound, "already_stored", lambda msg, kind: False)
    window = _Window(data)
    assert sticker_sound.download(window, _sticker()) is bool(saved)
    assert window.saved == saved


class _Panel:
    activate_message = ConversationsPanel.activate_message
    _space_toggles_playback = ConversationsPanel._space_toggles_playback

    def __init__(self):
        self.played = []

    def _toggle_audio_message_playback(self, msg):
        self.played.append(msg)

    def _is_separator(self, msg):
        return False

    def _can_view_order(self, msg):
        return False


def test_enter_and_space_play_the_sound_of_a_sticker():
    panel, msg = _Panel(), _sticker()
    panel.activate_message(msg)
    assert panel._space_toggles_playback(msg) is True
    assert panel.played == [msg, msg]


def test_a_plain_sticker_does_nothing_on_enter_or_space():
    panel, msg = _Panel(), _sticker(sound=None)
    panel.activate_message(msg)
    assert panel._space_toggles_playback(msg) is False
    assert panel.played == []


def test_no_played_receipt_for_a_sticker():
    # a bare object: anything past the early return would raise
    MessageActionsMixin.mark_audio_message_played(object(), _sticker())


def test_cleaning_a_sticker_takes_its_sound_file_too():
    msg = _sticker()
    found = media_cleanup.scan(
        {"777@lid": [msg]}, {"photos"}, path_for=lambda kind, msg_id: kind,
        isfile=lambda path: True, getsize=lambda path: 10)
    assert sorted(c.path for c in found.candidates) == ["audioMessage", "stickerMessage"]


class _Playback:
    _toggle_playback = ConversationsPanel._toggle_playback
    _current_audio_id = None
    _audio_stream = None

    def __init__(self):
        self.main_window = _Window(OGG)
        self.main_window.output = lambda text: None
        self.main_window.i18n = _I18n()
        self.played = []

    def _stop_audio(self):
        pass

    def _play_audio(self, *args, **kwargs):
        self.played.append(args)


def test_a_sound_not_yet_on_disk_is_downloaded_as_a_sound(monkeypatch):
    asked = []
    monkeypatch.setattr(sticker_sound, "download", lambda window, msg: asked.append(msg))

    class _Now:
        def __init__(self, target, daemon):
            self.start = target

    monkeypatch.setattr(audio_playback.threading, "Thread", _Now)
    monkeypatch.setattr(audio_playback.wx, "CallAfter", lambda call, *args, **kwargs: None)
    msg = _sticker()
    _Playback()._toggle_playback(msg["key"]["id"], 3, msg, "missing.msv", ".ogg")
    assert asked == [msg]
