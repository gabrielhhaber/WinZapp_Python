"""The chat-list preview of a video: a "seconds" of 0 means the sender left the
length out (core.utils.video_seconds), so it must not read "0:00" -- the
message list already says nothing in that case, and a length WinZapp measured
off the file wins. Found when a 3 minute video sent from this app showed
"vídeo 0:00" in the list."""

from types import SimpleNamespace

from core.utils import MEASURED_SECONDS_KEY
from main import MainWindow
from tests.locales import load_strings

STRINGS = load_strings("pt-BR")
JID = "5511999990000@s.whatsapp.net"


class _Stub:
    _counts_as_last_message = classmethod(MainWindow._counts_as_last_message.__func__)
    _last_msg_preview = MainWindow._last_msg_preview
    _PREVIEW_MESSAGE_TYPES = MainWindow._PREVIEW_MESSAGE_TYPES

    def __init__(self):
        self.i18n = SimpleNamespace(t=lambda key: STRINGS.get(key, key))
        self.settings = {}

    def self_reference_label(self):
        return "Eu"

    def _normalize_jid(self, jid):
        return jid

    def _is_self_jid(self, jid):
        return False

    def _resolve_contact_name(self, chat):
        return ""

    def _preview_sender_from_jid(self, jid):
        return ""


def _preview(**video):
    message = {"key": {"id": "V", "fromMe": True}, "messageType": "videoMessage",
               "message": {"videoMessage": video}, "messageTimestamp": 1_700_000_000}
    return _Stub()._last_msg_preview(
        {"remoteJid": JID, "messages": {"messages": {"records": [message]}}})


def test_a_stated_length_is_shown():
    assert "3:02" in _preview(seconds=182)


def test_a_stated_zero_is_not_a_length():
    assert "0:00" not in _preview(seconds=0)
    assert "0:00" not in _preview(seconds="0")
    assert "0:00" not in _preview()


def test_the_length_measured_off_the_file_wins():
    assert "3:02" in _preview(seconds=0, **{MEASURED_SECONDS_KEY: 182})
