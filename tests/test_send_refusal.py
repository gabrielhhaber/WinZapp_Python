"""Sends that certainly did not go out are not told as "not confirmed" (#1091),
and calls to WinZapp's own server never go through a proxy."""

import json

import pytest
import requests
from requests.utils import select_proxy

from core import send_refusal
from core.loopback_http import LoopbackDirectSession, is_loopback
from core.send_contract import SendContractError, accepted_message_id
from core.unsent_rows import confirmed_row
from main import MainWindow
from main_window import http_pool


class _I18n:
    def t(self, key):
        return key + " {code}" if key == "send_refused_error" else key


def _response(status, body):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    return response


# ── the local server and the proxy ───────────────────────────────────────────

@pytest.mark.parametrize("url, expected", [
    ("http://127.0.0.1:6300/api/x", True), ("http://localhost:6300", True),
    ("http://[::1]:6300/", True), ("https://web.whatsapp.com/", False),
    ("http://127.0.0.1.example.com/", False), ("http://[broken", False), (None, False),
])
def test_what_counts_as_this_computer(url, expected):
    assert is_loopback(url) is expected


@pytest.mark.parametrize("name", ["HTTP_PROXY", "ALL_PROXY"])
def test_a_system_proxy_is_not_given_the_local_calls(monkeypatch, name):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv(name, "http://10.9.9.9:8080")
    session = LoopbackDirectSession()

    def proxy_of(url):
        merged = session.merge_environment_settings(url, {}, None, None, None)
        return select_proxy(url, merged["proxies"])

    assert not proxy_of("http://127.0.0.1:6300/api/x/send-message")
    assert proxy_of("http://example.com/") == "http://10.9.9.9:8080"


def test_every_call_to_the_api_uses_that_session():
    assert isinstance(http_pool._http_session, LoopbackDirectSession)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_the_event_stream_ignores_the_environment_s_proxy(monkeypatch, host):
    """It is a WebSocket from the start, which the session above has no say in."""
    from websocket._url import get_proxy_info

    from core.loopback_http import websocket_direct
    monkeypatch.setenv("http_proxy", "http://10.9.9.9:8080")
    monkeypatch.setenv("no_proxy", "example.com")
    assert get_proxy_info(host, False)[0] == "10.9.9.9"
    direct = websocket_direct()["http_no_proxy"]
    assert get_proxy_info(host, False, no_proxy=direct)[0] is None
    # What the user excluded stays excluded, and the rest keeps the proxy.
    assert get_proxy_info("example.com", False, no_proxy=direct)[0] is None
    assert get_proxy_info("other.example", False, no_proxy=direct)[0] == "10.9.9.9"


def test_the_event_stream_is_given_those_options(monkeypatch):
    from core import websocket_client
    from core.loopback_http import websocket_direct
    given = {}

    class Stop(Exception):
        pass

    def client(**options):
        given.update(options)
        raise Stop

    monkeypatch.setattr(websocket_client.socketio, "Client", client)
    monkeypatch.setattr(websocket_client, "I18n", lambda _window: type("I", (), {"get_language": lambda self: ""})())
    with pytest.raises(Stop):
        websocket_client.WebSocketClient(None, None, "s:h")
    assert given["websocket_extra_options"] == websocket_direct()
    assert isinstance(given["http_session"], LoopbackDirectSession)


# ── refusals ─────────────────────────────────────────────────────────────────

def test_the_bridges_refusal_is_read_with_its_number():
    refused = send_refusal.refused_response(
        _response(409, {"code": "send_refused", "serverError": 463}), _Window())
    assert refused == {"ok": False, "retry": False, "reason": "refused",
                       "error": "send_refused_error 463"}


@pytest.mark.parametrize("status, body", [
    (500, {"code": "send_refused"}), (409, {"code": "muse_secret_missing"}),
    (409, []), (200, {"status": "success"}),
])
def test_no_other_answer_is_a_refusal(status, body):
    assert send_refusal.refused_response(_response(status, body), None) is None


def test_a_negative_ack_keeps_whatsapps_number():
    with pytest.raises(SendContractError) as caught:
        accepted_message_id({"status": "success", "response": {
            "id": "true_5511@c.us_A", "ack": -1, "error": "send-message was rejected (ack=-1)"}})
    assert (caught.value.reason, caught.value.code) == ("rejected", -1)


@pytest.mark.parametrize("error, expected", [
    (requests.exceptions.ConnectTimeout("x"), True),
    (requests.exceptions.ConnectionError("Caused by NewConnectionError('...')"), True),
    (requests.exceptions.ConnectionError("Remote end closed connection"), False),
    (requests.exceptions.ReadTimeout("Read timed out"), False),
    (ValueError("Failed to establish a new connection"), False),
])
def test_only_a_connection_never_opened_proves_nothing_left(error, expected):
    assert send_refusal.never_connected(error) is expected


# ── what the user is told ────────────────────────────────────────────────────

class _Window:
    background_mode = False
    i18n = _I18n()
    _on_message_unconfirmed = MainWindow._on_message_unconfirmed
    _on_message_refused = MainWindow._on_message_refused

    def __init__(self, cancelled=False):
        self.spoken, self.failed, self.cancelled = [], [], cancelled
        self.chats, self.settled, self.lists_repainted = {}, [], 0

    def _schedule_set_chats(self):
        self.lists_repainted += 1

    def output(self, text, interrupt=False):
        self.spoken.append(text)

    def _is_cancelled_send(self, local_id):
        return self.cancelled

    def _virtual_buffer_send_settled(self, local_id, outcome):
        self.settled.append((local_id, outcome))
        return False

    def _on_message_failed(self, local_id, error="", show_dialog=False):
        self.failed.append((local_id, error, show_dialog))


def test_the_third_unconfirmed_send_in_a_row_says_what_to_do_once():
    window = _Window()
    for n in range(5):
        window._on_message_unconfirmed(str(n))
    assert window.spoken.count("sends_never_confirmed") == 1
    assert window.spoken[3] == "sends_never_confirmed"     # right after the third
    send_refusal.streak_of(window).confirmed()
    window._on_message_unconfirmed("a")
    window._on_message_unconfirmed("b")
    assert window.spoken.count("sends_never_confirmed") == 1


def test_the_hint_waits_for_a_moment_it_can_be_heard():
    """In the background nothing is spoken, so it was not said yet."""
    window = _Window()
    window.background_mode = True
    for n in range(4):
        window._on_message_unconfirmed(str(n))
    assert window.spoken == []
    window.background_mode = False
    window._on_message_unconfirmed("a")
    window._on_message_unconfirmed("b")
    assert window.spoken.count("sends_never_confirmed") == 1


def _chat(*records):
    return {"c": {"messages": {"messages": {"records": list(records)}}}}


def test_a_message_its_echo_already_confirmed_is_not_told_as_unconfirmed():
    window = _Window()
    for n in range(2):
        window._on_message_unconfirmed(str(n))
    window.spoken.clear()
    window.chats = _chat({"_local_id": "L", "key": {"id": "3EB0"}})
    window._on_message_unconfirmed("L")
    assert window.spoken == [] and window.settled[-1] == ("L", "sent")
    before = window.lists_repainted
    window._on_message_unconfirmed("x")         # counted from the start again
    assert window.lists_repainted == before + 1     # its preview said "pending"
    assert window.spoken == ["message_send_unconfirmed"]


@pytest.mark.parametrize("chats, expected", [
    (None, False), ({}, False), (_chat({"_local_id": "L", "key": {"id": "L"}}), False),
    (_chat({"_local_id": "M", "key": {"id": "R"}}), False), (_chat({"_local_id": "L", "key": {"id": "R"}}), True)])
def test_what_an_echo_confirmed(chats, expected):
    assert (confirmed_row(chats, "L") is not None) is expected


@pytest.mark.parametrize("recording, played", [(True, 1), (False, 0)])
def test_a_recording_its_echo_confirmed_still_gets_its_sound(recording, played):
    """Its sound waits for the answer of the send, and this is the answer."""
    window, sounds = _Window(), []
    window.message_sent_sound = type("S", (), {"play": lambda self: sounds.append(1)})()
    window.chats = _chat({"_local_id": "L", "key": {"id": "3EB0"}, "_is_voice_recording": recording})
    window._on_message_unconfirmed("L")
    assert len(sounds) == played


def _text(text, kind="conversation", **more):
    body = {"conversation": text} if kind == "conversation" else {"extendedTextMessage": {"text": text}}
    return {"messageType": kind, "message": body, **more}


def test_a_late_echo_finds_its_own_unconfirmed_text_and_no_other():
    first, second = (_text(t, _send_unconfirmed=True, _local_id=t) for t in ("a", "b"))
    sent = _text("c", _local_id="c")
    rows = [first, sent, second]
    assert send_refusal.unconfirmed_text_row(rows, _text("b", "extendedTextMessage")) is second
    for other in (_text("c"), _text("z"), _text(""), {"messageType": "audioMessage", "message": {}}):
        assert send_refusal.unconfirmed_text_row(rows, other) is None


@pytest.mark.parametrize("echoed_at, claims", [(10, False), (99_700, True), (100_005, True)])
def test_an_echo_older_than_the_unsent_row_does_not_claim_it(echoed_at, claims):
    """A backlog can bring an old "ok" sent from the phone after a new one failed."""
    row = _text("ok", _send_unconfirmed=True, _local_id="L", messageTimestamp=100_000)
    found = send_refusal.unconfirmed_text_row([row], _text("ok", messageTimestamp=echoed_at))
    assert (found is row) is claims


@pytest.mark.parametrize("cancelled, dialog, spoken", [
    (False, False, ["why"]), (False, True, []), (True, False, [])])
def test_a_refused_message_is_marked_failed_and_said_once(cancelled, dialog, spoken):
    window = _Window(cancelled)
    window._on_message_refused("L", "why", dialog)
    assert window.failed == [("L", "why", dialog)] and window.spoken == spoken
