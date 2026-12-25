"""Read receipts for live arrivals with Stay online or the virtual buffer."""
from unittest.mock import Mock

import pytest

from main_window import incoming_notification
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
def test_background_arrival(open_chat, away, enabled, muted, expected):
    jid = "123@s.whatsapp.net"
    window = _StubMainWindow(open_jid=jid if open_chat else "", window_active=False,
                             muted_jids=[jid] if muted else [])
    window.settings["user_interface"] = {"away_enabled": enabled}
    window.is_user_away = lambda: away
    window._virtual_buffer_incoming = Mock(return_value="done")
    window.on_new_message({
        "key": {"remoteJid": jid, "id": "live", "fromMe": False},
        "messageType": "conversation", "message": {"conversation": "Hello"},
    })

    assert window.read_marked == ([(jid, True)] if expected else [])
    assert window._virtual_buffer_incoming.call_count == (0 if muted else 1)
    assert not window.spoken and not window.notification_manager.sent


@pytest.mark.parametrize("idle, open_chat, muted, expected", [
    (0, False, False, True),
    (179, False, True, True),
    (180, False, False, False),
    (180, True, False, False),
    (None, False, False, False),
    (None, True, False, True),
])
def test_stay_online_uses_computer_activity_for_every_chat(
        monkeypatch, idle, open_chat, muted, expected):
    jid = "456@s.whatsapp.net"
    window = _StubMainWindow(open_jid=jid if open_chat else "", window_active=open_chat,
                             muted_jids=[jid] if muted else [])
    window.settings["user_interface"] = {
        "stay_online_in_background": True, "away_minutes": 3,
    }
    # WinZapp itself can be idle during computer use, or active at the cutoff.
    window.is_user_away = lambda: idle is not None and not open_chat
    monkeypatch.setattr(incoming_notification, "system_idle_seconds", lambda: idle)
    window.on_new_message({
        "key": {"remoteJid": jid, "id": "live", "fromMe": False},
        "messageType": "conversation", "message": {"conversation": "Hello"},
    })
    assert window.read_marked == ([(jid, True)] if expected else [])
    if not expected:
        assert window.chats[jid]["unreadCount"] == 1
