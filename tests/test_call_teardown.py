"""A call ends here with the connection it needs (core/call_teardown.py): the
window goes and the microphone closes, whichever place gives the connection up."""
from types import SimpleNamespace

import pytest

from core import call_teardown
from core.call_matching import end_call_payload
from core.call_teardown import connection_lost, drop_calls, end_call_without_connection
from core.websocket_client import WebSocketClient
from main import MainWindow


@pytest.fixture(autouse=True)
def _no_speech(monkeypatch):
    """What the end says is in tests/test_call_end_words.py, and what the others are
    told about the microphone in tests/test_call_mute_state.py."""
    monkeypatch.setattr(call_teardown, "_say_the_call_ended", lambda *_a: None)
    monkeypatch.setattr(call_teardown.wx, "CallAfter", lambda *_a: None)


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


# ------------------------------------------- a drop during a Neonize call
class _Held(_Window):
    """In a Neonize call; `answers` is what the bridge says of it at each ask
    (True, False, or None for no answer), the last one repeated."""

    def __init__(self, answers=(True,), call_id="C1"):
        super().__init__()
        self._active_voice_call = {"call_id": call_id}
        self.answers = list(answers)
        self.asked, self.ended, self.now = [], [], 0.0

    def _uses_neonize(self):
        return True

    def _post_call_control(self, endpoint, payload, *, timeout=15):
        self.asked.append((endpoint, payload))
        live = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if live is None:
            raise ConnectionError()
        return SimpleNamespace(status_code=200, json=lambda: {
            "response": {"live": live, "state": "ACTIVE" if live else "ENDED"}})

    def _ensure_page_call_ended(self, call_id, *, delay=1.5):
        self.ended.append(call_id)

    def hold(self, on_pause=lambda now: None):
        def pause(seconds):
            self.now += seconds
            on_pause(self.now)
        call_teardown._hold_call(self, self._active_voice_call, pause, lambda: self.now)


def test_a_short_drop_does_not_end_a_neonize_call():
    window = _Held()
    window.hold(lambda now: setattr(window, "_wa_connected", now >= 10))
    assert window.order == [] and window.ended == [] and window.now == 10
    assert window.asked[0] == ("status", {"callId": "C1"})


def test_a_long_drop_ends_the_call_here_and_in_the_bridge():
    window = _Held()
    window.hold()
    assert window.order == ["call"] and window.ended == ["C1"]
    assert window.now == call_teardown.HOLD_LIMIT


@pytest.mark.parametrize("answers,asks", [
    ((True, False), 2),                         # it ended during the drop
    ((None,), call_teardown.HOLD_MISSES),       # the bridge is gone
    ((None, True, None, None, None), 5),        # one lost answer is not three
])
def test_a_call_the_bridge_no_longer_has_ends_before_the_limit(answers, asks):
    window = _Held(answers)
    window.hold()
    assert window.order == ["call"] and len(window.asked) == asks


def test_a_call_that_ended_during_the_drop_ends_even_when_whatsapp_is_back():
    window = _Held((False,))
    window._wa_connected = True
    window.hold()
    assert window.order == ["call"]


def test_the_hold_never_touches_the_call_that_replaced_the_held_one():
    window = _Held((False,))
    other = {"call_id": "C2"}
    window.hold(lambda now: setattr(window, "_active_voice_call", other))
    assert window.order == [] and window.ended == [] and window._active_voice_call is other


def test_a_call_still_being_placed_is_cancelled_for_its_own_worker_to_end():
    window = _Held(call_id="outgoing:5511@c.us")
    window._outgoing_call_attempt = {"cancelled": False}
    window.hold()
    assert window.asked == [] and window.ended == [] and window.order == ["call"]
    assert window._outgoing_call_attempt["cancelled"] is True


def test_repeated_drop_reports_watch_a_call_once_and_a_confirmed_one_ends_it(monkeypatch):
    started = []
    monkeypatch.setattr(call_teardown.threading, "Thread", lambda **kw: SimpleNamespace(
        start=lambda: started.append(kw["args"])))
    window = _Held()
    connection_lost(window, "a drop")
    connection_lost(window, "a drop")
    assert len(started) == 1 and window.order == []
    connection_lost(window, "unlinked", confirmed=True)
    assert window.order == ["call"]
    connection_lost(window, "no call")
    assert len(started) == 1


def test_a_hang_up_names_the_call_only_when_whatsapp_gave_it_an_id():
    assert end_call_payload("ABC123") == {"callId": "ABC123"}
    for unknown in ("", None, "outgoing:5511@c.us", "5511@c.us"):
        assert end_call_payload(unknown) == {}
