"""The size of a photo, video or audio is kept on the stored message.

Only documents kept it, so the Media tab could not show or sort by the size of anything
else. WebSocketClient._normalize_wpp_message() touches no I/O, so it is exercised as a
plain function against a small stub, like tests/test_normalize_document_forward.py.
"""

import pytest

from core.media_tab_order import MEDIA_SIZE_KEY
from core.websocket_client import WebSocketClient


class _Stub:
    _normalize_wpp_message = WebSocketClient._normalize_wpp_message
    _clean_jid = WebSocketClient._clean_jid


def _msg(kind, **overrides):
    msg = {
        "id": "true_5511999999999@c.us_ABC123",
        "from": "5511999999999@c.us",
        "to": "5511999999999@c.us",
        "fromMe": True,
        "timestamp": 1700000000,
        "type": kind,
    }
    msg.update(overrides)
    return msg


@pytest.mark.parametrize("kind, key", [
    ("image", "imageMessage"), ("video", "videoMessage"), ("audio", "audioMessage"),
    ("ptt", "audioMessage"),
])
def test_media_size_is_kept(kind, key):
    result = _Stub()._normalize_wpp_message(_msg(kind, size=4096))
    body = result["message"][key]
    assert body[MEDIA_SIZE_KEY] == 4096
    # fileLength gates the auto-download and AI size limits, which never saw one for these.
    assert "fileLength" not in body


@pytest.mark.parametrize("kind, key", [
    ("image", "imageMessage"), ("video", "videoMessage"), ("audio", "audioMessage"),
])
def test_media_size_falls_back_to_media_data(kind, key):
    result = _Stub()._normalize_wpp_message(_msg(kind, mediaData={"size": 777}))
    assert result["message"][key][MEDIA_SIZE_KEY] == 777


@pytest.mark.parametrize("kind, key", [
    ("image", "imageMessage"), ("video", "videoMessage"), ("audio", "audioMessage"),
])
def test_no_size_reported_adds_no_field(kind, key):
    result = _Stub()._normalize_wpp_message(_msg(kind))
    assert MEDIA_SIZE_KEY not in result["message"][key]
    assert "fileLength" not in result["message"][key]
