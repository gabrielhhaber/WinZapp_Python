"""Every kind of message answers a failed send by the same rules.

The text's sender knew that a 5xx is never sent again; the voice's, the file's
and the contact card's did not, and sent a second copy to the old address or
through the queue's retries (review of 2026-12-26, #1091).
"""

import json

import pytest
import requests

from main import MainWindow
from tests.god_modules import patch_main_global

LID, NUMBER = "10000000000001@lid", "10000000000001@c.us"
SENT = {"status": "success", "response": [{"id": "true_x_3EB0ABC"}]}
REFUSED = {"status": "error", "code": "send_refused", "serverError": 463}


class _I18n:
    def t(self, key):
        return key + " {code}" if key == "send_refused_error" else key


class _Window:
    send_text_message = MainWindow.send_text_message
    send_audio_message = MainWindow.send_audio_message
    send_media_attachment = MainWindow.send_media_attachment
    send_contact_attachment = MainWindow.send_contact_attachment
    send_poll_message = MainWindow.send_poll_message
    _check_wa_connection_closed = MainWindow._check_wa_connection_closed
    _classify_send_exception = MainWindow._classify_send_exception
    wpp_server, wpp_port, token, my_jid, my_lid = "http://127.0.0.1", 6300, "s:h", "", ""
    i18n = _I18n()

    def __init__(self):
        self.connected = []

    def _resolve_jid_for_send(self, jid):
        return jid

    def _legacy_phone_for_send(self, jid):
        return jid.replace("@lid", "@c.us")

    def _build_link_preview_options(self, _preview):
        return {}

    def _set_wa_connected(self, connected, reason="", **_kwargs):
        self.connected.append(connected)


def _document(window, tmp_path):
    path = tmp_path / "report.pdf"
    path.write_bytes(b"%PDF-1.4")
    return window.send_media_attachment(LID, str(path), "document")


KINDS = {
    "text": lambda window, _tmp: window.send_text_message(LID, "oi"),
    "voice": lambda window, _tmp: window.send_audio_message(LID, "v.wav", ogg_bytes=b"ogg"),
    "file": _document,
    "contact": lambda window, _tmp: window.send_contact_attachment(LID, {"remoteJid": NUMBER}),
    "poll": lambda window, _tmp: window.send_poll_message(
        LID, {"name": "Q", "options": ["a", "b"], "selectable": 1}),
}


@pytest.fixture(params=sorted(KINDS))
def send(request, monkeypatch, tmp_path):
    """send(*answers) -> (result, how many requests left, window)."""
    def run(*answers):
        queue, sent, window = list(answers), [], _Window()

        def post(url, **_kwargs):
            sent.append(url)
            answer = queue.pop(0)
            if isinstance(answer, Exception):
                raise answer
            status, body = answer
            response = requests.Response()
            response.status_code, response._content = status, json.dumps(body).encode()
            return response

        patch_main_global(monkeypatch, "api_post", post)
        monkeypatch.setattr("main_window.poll_sending.api_post", post)
        return KINDS[request.param](window, tmp_path), len(sent), window
    return run


def test_a_server_error_is_never_sent_again(send):
    result, requests_made, _window = send((500, {"status": "error", "message": "x"}))
    assert requests_made == 1
    assert result["ambiguous"] is True and result["retry"] is False


@pytest.mark.parametrize("name", ["ProtocolError", "TargetCloseError"])
def test_a_page_that_went_away_during_the_send_is_not_sent_again(send, name):
    """What Node really answers for "Promise was collected": the error as an
    object. It was read as "disconnected, not sent" and queued, so the message
    left again with the session. The connection is still marked as down."""
    result, requests_made, window = send(
        (500, {"status": "Error", "error": {"name": name, "message": "Promise was collected"}}))
    assert requests_made == 1 and False in window.connected
    assert result["ambiguous"] is True and not result.get("disconnected") and result["retry"] is False


def test_a_definite_refusal_of_the_lid_tries_the_number_once(send):
    result, requests_made, _window = send((400, {"status": "error"}), (201, SENT))
    assert (result, requests_made) == ("3EB0ABC", 2)


def test_the_number_s_own_server_error_is_not_sent_again_either(send):
    result, requests_made, _window = send((400, {"status": "error"}), (500, {"status": "error"}))
    assert requests_made == 2 and result["ambiguous"] is True and result["retry"] is False


@pytest.mark.parametrize("before", [[], [(400, {"status": "error"})]])
def test_whatsapps_refusal_is_told_with_its_number(send, before):
    result, requests_made, _window = send(*before, (409, REFUSED))
    assert requests_made == len(before) + 1
    assert result == {"ok": False, "retry": False, "reason": "refused", "error": "send_refused_error 463"}


def test_with_whatsapp_disconnected_it_stays_queued(send):
    result, requests_made, window = send((404, {"response": None, "status": "Disconnected"}))
    assert requests_made == 1 and result["disconnected"] is True and result["retry"] is False
    assert False in window.connected


def test_without_the_local_server_it_stays_queued(send):
    error = requests.exceptions.ConnectionError("Caused by NewConnectionError('refused')")
    result, _requests, _window = send(error)
    assert result["disconnected"] is True and not result.get("ambiguous")


def test_an_answer_that_never_came_is_not_a_failure(send):
    result, requests_made, _window = send(requests.exceptions.ReadTimeout("Read timed out"))
    assert requests_made == 1 and result["ambiguous"] is True and result["retry"] is False


def test_a_negative_ack_is_a_refusal(send, request):
    result, _requests, _window = send((201, {"status": "success", "response": [
        {"id": "true_x_A", "ack": -1, "error": "send was rejected (ack=-1)"}]}))
    assert result["ok"] is False and result["retry"] is False
    if "file" in request.node.name:
        assert result["error"] == "media_unsupported_error"     # its own words
    else:
        assert result["error"] == "send_refused_error -1"
