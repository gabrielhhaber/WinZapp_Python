"""A sticker with sound is named as one (core/sound_sticker.py)."""

import pytest

from core import sound_sticker
from core.notification_manager import format_notification_body
from core.websocket_client import WebSocketClient
from ui.conversations import ConversationsPanel


class _I18n:
    def t(self, key):
        return key


SOUND = {
    "directPath": "/v/sound",
    "deprecatedMms3Url": "https://mmg.whatsapp.net/v/sound",
    "mediaKey": "a2V5",
    "size": 1200,
    "mimetype": "audio/ogg; codecs=opus",
    "duration": 3,
}


def test_the_descriptor_keeps_what_fetching_the_sound_needs():
    kept = sound_sticker.descriptor(dict(SOUND, somethingElse=1, filehash=None))
    assert kept == SOUND


@pytest.mark.parametrize("raw", [
    None,
    "audio",
    {},
    dict(SOUND, mimetype="image/webp"),
    dict(SOUND, directPath="", deprecatedMms3Url=None),
])
def test_no_usable_sound_is_a_plain_sticker(raw):
    assert sound_sticker.descriptor(raw) is None


def test_the_label_follows_the_stored_sound():
    plain = {"stickerMessage": {"mimetype": "image/webp"}}
    with_sound = {"stickerMessage": {sound_sticker.FIELD: SOUND}}
    assert sound_sticker.label(plain, _I18n()) == "sticker"
    assert sound_sticker.label(with_sound, _I18n()) == "sticker_with_sound"
    assert sound_sticker.label(None, _I18n()) == "sticker"


def test_the_notification_names_a_sticker_with_sound():
    msg = {"messageType": "stickerMessage",
           "message": {"stickerMessage": {sound_sticker.FIELD: SOUND}}}
    assert format_notification_body(msg, None, _I18n()) == "sticker_with_sound"


class _Normalizer:
    _normalize_wpp_message = WebSocketClient._normalize_wpp_message
    _clean_jid = WebSocketClient._clean_jid


@pytest.mark.parametrize("sound", [SOUND, None])
def test_the_normalizer_keeps_the_sound_on_the_sticker(sound):
    raw = {"id": "false_777@lid_3EB0CCCCCCCCCCCCCCCC", "type": "sticker", "t": 1790000200,
           "from": "777@lid", "to": "999@lid", "fromMe": False, "mimetype": "image/webp",
           "chatId": {"server": "lid", "user": "777", "_serialized": "777@lid"}}
    if sound:
        raw[sound_sticker.FIELD] = sound
    sticker = _Normalizer()._normalize_wpp_message(raw)["message"]["stickerMessage"]
    assert sticker.get(sound_sticker.FIELD) == sound


class _Panel:
    _get_message_content = ConversationsPanel._get_message_content

    def __init__(self):
        self.main_window = type("MW", (), {"i18n": _I18n(), "app_name": "WinZapp"})()
        self._download_progress = {}


@pytest.mark.parametrize("sticker, expected", [
    ({sound_sticker.FIELD: SOUND}, "sticker_with_sound"),
    ({}, "sticker"),
])
def test_the_message_row_names_the_sticker(sticker, expected):
    msg = {"key": {"remoteJid": "777@lid", "fromMe": False, "id": "3EB0DDDDDDDDDDDDDDDD"},
           "messageType": "stickerMessage", "message": {"stickerMessage": sticker}}
    assert _Panel()._get_message_content(msg).startswith(expected)
    if expected == "sticker":
        assert not _Panel()._get_message_content(msg).startswith("sticker_with_sound")
