"""A call ends here with the connection it needs (core/call_teardown.py): the
window goes and the microphone closes, whichever place gives the connection up."""
from types import SimpleNamespace

import pytest

from core.call_teardown import drop_calls, end_call_without_connection
from core.websocket_client import WebSocketClient
from main import MainWindow


class _Window:
    """In a call; `order` is what happened, up to the pairing dialog."""

    def __init__(self, call=True, error=None, ringing=False):
        self._active_voice_call = {"call_id": "C1"} if call else None
        self._active_incoming_calls = {"IN1": {}} if ringing else {}
        self.error = error
        self.order = []
        self.settings = {"privateinfo": {}}
        self.app_name = "WinZapp"
        self.connect = self
        self.ws = SimpleNamespace(sio=SimpleNamespace(
            connected=True, disconnect=lambda: self.order.append("socket")))
        self.error_sound = SimpleNamespace(play=lambda: None)
        # _set_wa_connected() goes no further than the teardown
        self.token = "t"
        self._wa_connected = self._auto_offline = False
        self._shutting_down = False

    def _stop_voice_call_audio(self):
        self.order.append("call")
        self._active_voice_call = None
        if self.error:
            raise self.error

    def stop_all_incoming_call_alerts(self):
        self.order.append("ring")
        self._active_incoming_calls.clear()
        if self.error:
            raise self.error

    def _get_wa_token(self):
        return ""                       # no close-session request in a test

    def _set_wa_token(self, value):
        self.order.append("token")

    def save_settings(self):
        pass

    clear_local_data = _reset_startup_probe = save_settings

    def show_connection_dial(self):
        self.order.append("dialog")


def test_only_a_call_in_progress_is_ended_and_an_error_is_not_passed_on():
    idle, busy, broken = _Window(call=False), _Window(), _Window(error=RuntimeError("device"))
    assert not end_call_without_connection(idle, "x") and idle.order == []
    assert end_call_without_connection(busy, "x") and busy.order == ["call"]
    assert end_call_without_connection(broken, "x") and broken.order == ["call"]


@pytest.mark.parametrize("wipe", [True, False])
def test_disconnecting_the_account_ends_the_call_first(wipe):
    window = _Window()
    MainWindow._on_disconnect(window, wipe=wipe)
    assert window.order == ["call", "token", "socket", "dialog"]


def test_an_account_unlinked_on_the_phone_ends_the_call_before_the_message(monkeypatch):
    window = _Window()
    monkeypatch.setattr("core.websocket_client.wx.MessageBox",
                        lambda *a, **k: window.order.append("message"))
    client = SimpleNamespace(main_window=window, sio=window.ws.sio, connect=window,
                             i18n=SimpleNamespace(t=lambda key: key))
    WebSocketClient._reset_credentials_and_show_pairing(client, "logged_out")
    assert window.order == ["call", "message", "token", "socket", "dialog"]


def test_a_ringing_call_stops_when_the_account_goes_and_only_then():
    leaving, broken = _Window(ringing=True), _Window(ringing=True, error=RuntimeError("x"))
    drop_calls(leaving, "x")
    drop_calls(broken, "x")
    assert leaving.order == broken.order == ["call", "ring"]
    ringing = _Window(call=False, ringing=True)
    assert not end_call_without_connection(ringing, "a drop") and ringing.order == []
    MainWindow._on_disconnect(ringing)
    assert ringing.order == ["ring", "token", "socket", "dialog"]


def test_going_offline_ends_the_call():
    """Through the shared rule too (the rest of the offline path is tested in
    the connection tests): `_wa_connected` was already false here, so the
    method returns right after the teardown."""
    window = _Window()
    window._auto_offline = True
    window._self_inflicted_teardown_expected = lambda: False
    MainWindow._set_wa_connected(window, False, "test", False)
    assert window.order == ["call"]
