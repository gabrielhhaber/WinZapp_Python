"""Read receipts for live arrivals while reading through the virtual buffer."""
from unittest.mock import Mock

import pytest

from main_window import message_events
from tests.test_archived_chat_sound_tts import _StubMainWindow


@pytest.mark.parametrize("enabled, away, active, seconds, expected", [
    (True, False, False, 0, True),
    (True, False, True, 0, True),
    (True, True, False, 10, False),
    (True, True, True, 10, False),
    (False, False, False, 10, False),
    (False, False, True, 4.99, False),
    (False, False, True, 5, True),
])
def test_open_chat_read_on_arrival(enabled, away, active, seconds, expected):
    from core.away_mode import should_mark_open_chat_read

    assert should_mark_open_chat_read(
        enabled=enabled, away=away, window_active=active, focused_seconds=seconds,
    ) is expected


@pytest.mark.parametrize("open_chat, away, enabled, muted, expected", [
    (True, False, True, False, True),
    (True, False, True, True, True),
    (True, True, True, False, False),
    (True, False, False, False, False),
    (False, False, True, False, False),
])
def test_background_arrival(monkeypatch, open_chat, away, enabled, muted, expected):
    jid = "123@s.whatsapp.net"
    window = _StubMainWindow(open_jid=jid if open_chat else "", window_active=False,
                             muted_jids=[jid] if muted else [])
    window.settings["user_interface"] = {"away_enabled": enabled}
    window.is_user_away = lambda: away
    window._virtual_buffer_incoming = Mock(return_value="done")
    threads = Mock()
    monkeypatch.setattr(message_events, "threading", threads)
    window.on_new_message({
        "key": {"remoteJid": jid, "id": "live", "fromMe": False},
        "messageType": "conversation", "message": {"conversation": "Hello"},
    })

    if expected:
        threads.Thread.assert_called_once_with(
            target=window.mark_conversation_as_read, args=(jid, True), daemon=True)
        threads.Thread.return_value.start.assert_called_once_with()
    else:
        threads.Thread.assert_not_called()
    assert window._virtual_buffer_incoming.call_count == (0 if muted else 1)
    assert not window.spoken and not window.notification_manager.sent
