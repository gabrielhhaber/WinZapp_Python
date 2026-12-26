"""Sends that certainly did not go out are not told as "not confirmed" (#1091),
and calls to WinZapp's own server never go through a proxy."""

import json

import pytest
import requests
from requests.utils import select_proxy

from core import send_refusal
from core.loopback_http import LoopbackDirectSession, is_loopback
from core.send_contract import SendContractError, accepted_message_id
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

    def output(self, text, interrupt=False):
        self.spoken.append(text)

    def _is_cancelled_send(self, local_id):
        return self.cancelled

    def _virtual_buffer_send_settled(self, local_id, outcome):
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


@pytest.mark.parametrize("cancelled, dialog, spoken", [
    (False, False, ["why"]), (False, True, []), (True, False, [])])
def test_a_refused_message_is_marked_failed_and_said_once(cancelled, dialog, spoken):
    window = _Window(cancelled)
    window._on_message_refused("L", "why", dialog)
    assert window.failed == [("L", "why", dialog)] and window.spoken == spoken
