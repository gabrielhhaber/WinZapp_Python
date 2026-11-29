"""A private presence update without a ``state`` is not an offline transition."""

from core.websocket_client import WebSocketClient


class _Main:
    def __init__(self):
        self.calls = []

    def on_presence_update(self, jid, presences, **kwargs):
        self.calls.append((jid, presences))


class _Stub:
    on_wpp_presence_changed = WebSocketClient.on_wpp_presence_changed
    _belongs_to_this_session = lambda self, info: True  # noqa: E731

    def __init__(self):
        self.main_window = _Main()


def _run(monkeypatch, payload):
    monkeypatch.setattr("core.websocket_client.wx.CallAfter", lambda fn, *a: fn(*a))
    stub = _Stub()
    stub.on_wpp_presence_changed(payload)
    return stub.main_window.calls


def test_private_update_without_state_keeps_presence_unknown(monkeypatch):
    calls = _run(monkeypatch, {"id": "5511999990000@c.us", "state": None, "isOnline": True})
    assert calls[0][1]["5511999990000@c.us"]["lastKnownPresence"] == ""


def test_private_update_with_offline_state_is_unavailable(monkeypatch):
    calls = _run(monkeypatch, {"id": "5511999990000@c.us", "state": "offline"})
    assert calls[0][1]["5511999990000@c.us"]["lastKnownPresence"] == "unavailable"
