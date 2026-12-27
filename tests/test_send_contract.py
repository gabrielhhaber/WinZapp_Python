"""A send WhatsApp already accepted must never be retried.

accepted_message_id() rejects the false-success bodies WPPConnect returns after
a WA-JS change — a 201 carrying no message id, a negative ACK, an embedded
error. The rejection happens *after* the message is on the network, so the one
thing it must never do is look like a transient failure: MessageQueue retries a
retryable failure up to four times, on top of the quote-less and legacy-@c.us
retries the send helpers try first, and every one of those is a real duplicate
delivered to the recipient. That is why the Node side reports the same verdict
inside its ordinary 201 body (messageController.ts's auditSendResult) instead
of throwing it into returnError, whose 500 main.py classifies as retryable.

So this file covers both halves: the pure function, and the return value the
send_* wrappers hand to MessageQueue.
"""

import types

import pytest

from core.send_contract import SendContractError, accepted_message_id
from main import MainWindow
from tests.god_modules import patch_main_global


def test_accepts_a_queued_message_with_an_id():
    body = {
        "status": "success",
        "response": [{"id": {"_serialized": "true_chat@c.us_ABC"}, "ack": 0}],
    }
    assert accepted_message_id(body) == "ABC"


@pytest.mark.parametrize(
    "result",
    [None, {}, {"ack": -1, "id": "ABC"}, {"error": "broken", "id": "ABC"}],
)
def test_rejects_false_success_results(result):
    with pytest.raises(SendContractError):
        accepted_message_id({"status": "success", "response": [result]})


def test_rejects_an_internal_send_result_failure():
    with pytest.raises(SendContractError):
        accepted_message_id({
            "status": "success",
            "response": [{
                "id": "ABC",
                "sendMsgResult": {"messageSendResult": "ERROR_UNKNOWN"},
            }],
        })


def test_rejects_http_success_without_api_success_status():
    with pytest.raises(SendContractError):
        accepted_message_id({"status": "error", "message": "failed"})


def test_a_negative_ack_is_reported_as_a_refusal_not_a_missing_id():
    """send_media_attachment() picks its user-facing string off `reason`, not
    off the English message — matching the text was how "ack=" became a
    substring test."""
    with pytest.raises(SendContractError) as excinfo:
        accepted_message_id({"status": "success", "response": [{"id": "A", "ack": -1}]})
    assert excinfo.value.reason == "rejected"


def test_the_annotated_body_the_node_side_really_sends_is_still_a_refusal():
    """The bare {"id", "ack": -1} above is not a shape production produces.

    describeSendRejection() (messageController.ts) tests the embedded error
    *before* the ACK and writes "send-file was rejected (ack=-1)" into the
    result, so every refusal reaching Python carries both halves. Reading the
    error first here made reason="rejected" unreachable in production: a user
    sending a file WhatsApp refuses was told "WhatsApp did not confirm this
    send — check the conversation before sending again", which sends a blind
    user off to inspect a conversation that, by construction, has nothing in
    it, instead of "the file appears to be corrupted or in a format WhatsApp
    cannot process".
    """
    body = {
        "status": "success",
        "response": [
            {"id": "A", "ack": -1, "error": "send-file was rejected (ack=-1)"}
        ],
    }
    with pytest.raises(SendContractError) as excinfo:
        accepted_message_id(body)
    assert excinfo.value.reason == "rejected"


def test_an_embedded_error_without_a_negative_ack_stays_unconfirmed():
    """The other body auditSendResult() produces — a 201 with no message id.
    Nothing says WhatsApp examined and refused anything, so the user is told
    to check the conversation, which is the right advice there."""
    body = {
        "status": "success",
        "response": [
            {"ack": 0, "error": "send-message returned success without a message id"}
        ],
    }
    with pytest.raises(SendContractError) as excinfo:
        accepted_message_id(body)
    assert excinfo.value.reason == "unconfirmed"


def test_the_accepted_send_results_are_the_ones_the_node_side_accepts():
    """Two halves of one contract: describeSendRejection() allows exactly
    SUCCESS and OK, so anything else must not pass here either."""
    for accepted in ("SUCCESS", "OK", "ok"):
        body = {
            "status": "success",
            "response": [
                {"id": "A", "sendMsgResult": {"messageSendResult": accepted}}
            ],
        }
        assert accepted_message_id(body) == "A"

    for refused in ("0", "ERROR_UNKNOWN"):
        body = {
            "status": "success",
            "response": [
                {"id": "A", "sendMsgResult": {"messageSendResult": refused}}
            ],
        }
        with pytest.raises(SendContractError):
            accepted_message_id(body)


def test_an_unconfirmable_body_is_not_reported_as_a_refusal():
    with pytest.raises(SendContractError) as excinfo:
        accepted_message_id({"status": "success", "response": [{"ack": 0}]})
    assert excinfo.value.reason == "unconfirmed"


class _Response:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body
        self.text = str(body)

    def json(self):
        return self._body


class _I18n:
    def t(self, key):
        return f"<{key}>"


class _SendStub:
    """Minimal stand-in for MainWindow for the send_* wrappers.

    MainWindow is a wx.Frame, so the method is exercised as a plain function
    against the handful of attributes it actually touches.
    """

    def __init__(self):
        self._lid_to_phone = {}
        self._phone_to_lid = {}
        self.token = "tok"
        self.wpp_server = "http://127.0.0.1"
        self.wpp_port = 6300
        self.i18n = _I18n()
        self.connection_calls = []

    def _set_wa_connected(self, connected, reason="", **kwargs):
        self.connection_calls.append((connected, reason))

    _resolve_jid_for_chat_state = MainWindow._resolve_jid_for_chat_state
    _resolve_jid_for_send = MainWindow._resolve_jid_for_send
    _legacy_phone_for_send = MainWindow._legacy_phone_for_send
    _build_link_preview_options = staticmethod(MainWindow._build_link_preview_options)
    _classify_send_exception = MainWindow._classify_send_exception
    send_text_message = MainWindow.send_text_message


class TestSendTextMessageNeverAsksForARetry:
    """The regression this file exists for: a 201 the contract rejects has to
    come back as a permanent failure, because the message is already sent."""

    @pytest.mark.parametrize(
        "body",
        [
            {"status": "success", "response": [{"ack": 0}]},          # no id
            {"status": "success", "response": [{"id": "A", "ack": -1}]},
            {"status": "success", "response": []},
            {"status": "success", "response": [{"error": "boom", "id": "A"}]},
            # What auditSendResult() puts in the body instead of throwing.
            {
                "status": "success",
                "response": [
                    {"ack": 0, "error": "send-message returned success without a message id"}
                ],
            },
        ],
    )
    def test_a_contract_violation_is_permanent(self, monkeypatch, body):
        import main

        patch_main_global(monkeypatch, "api_post", lambda *a, **k: _Response(201, body)
        )
        stub = _SendStub()

        result = stub.send_text_message("551199990001@s.whatsapp.net", "oi")

        assert isinstance(result, dict)
        assert result["ok"] is False
        assert result["retry"] is False

    def test_the_reported_error_is_translated_not_raw_english(self, monkeypatch):
        """It reaches msg.last_error and, for media, a wx.MessageBox."""
        import main

        patch_main_global(monkeypatch, "api_post",
            lambda *a, **k: _Response(201, {"status": "success", "response": [{"ack": 0}]}),
        )
        stub = _SendStub()

        result = stub.send_text_message("551199990001@s.whatsapp.net", "oi")

        assert result["error"] == "<send_not_confirmed_error>"

    def test_a_confirmed_send_still_returns_the_clean_id(self, monkeypatch):
        import main

        patch_main_global(monkeypatch, "api_post",
            lambda *a, **k: _Response(
                201,
                {
                    "status": "success",
                    "response": [{"id": {"_serialized": "true_chat@c.us_ABC"}, "ack": 0}],
                },
            ),
        )
        stub = _SendStub()

        assert stub.send_text_message("551199990001@s.whatsapp.net", "oi") == "ABC"


# ── A file refused for its size says so (the 2026-12-16 voice message) ───────

_TOO_LARGE = ("send-voice-base64 failed: File size 30.26 MB exceeds the upload "
              "limit of 16 MB for audio files")


def test_a_file_refused_for_its_size_is_too_large_with_its_limit():
    import pytest
    from core.send_contract import SendContractError, accepted_message_id, size_limit_mb
    with pytest.raises(SendContractError) as caught:
        accepted_message_id({"status": "success",
                             "response": [{"error": _TOO_LARGE, "ack": 0}]})
    assert caught.value.reason == "too_large"
    assert size_limit_mb(caught.value) == "16"


def test_a_limit_in_gb_is_given_in_mb():
    from core.send_contract import SendContractError, size_limit_mb
    exc = SendContractError("File size 2.1 GB exceeds the upload limit of 2 GB for "
                            "document files", "too_large")
    assert size_limit_mb(exc) == "2048"


def test_any_other_failure_has_no_size_limit():
    from core.send_contract import SendContractError, size_limit_mb
    assert size_limit_mb(SendContractError("send-file was rejected (ack=-1)", "rejected")) == ""
    assert size_limit_mb(ValueError("bad json")) == ""


class _VoiceStub(_SendStub):
    send_audio_message = MainWindow.send_audio_message
    _serialize_quoted_id = MainWindow._serialize_quoted_id
    _check_wa_connection_closed = MainWindow._check_wa_connection_closed


def test_a_voice_message_refused_for_its_size_says_so(monkeypatch):
    """Not "WhatsApp did not confirm this send — check the chat": nothing was
    sent, and the user is told the limit instead."""
    patch_main_global(monkeypatch, "api_post", lambda *a, **k: _Response(
        201, {"status": "success", "response": [{"error": _TOO_LARGE, "ack": 0}]}))
    stub = _VoiceStub()
    stub.i18n = types.SimpleNamespace(t=lambda key: f"<{key} {{max_mb}}>")

    result = stub.send_audio_message("551199990001@s.whatsapp.net", "v.wav",
                                     ogg_bytes=b"ogg")

    assert result == {"ok": False, "retry": False, "error": "<media_too_large 16>"}


class _MediaStub(_SendStub):
    send_media_attachment = MainWindow.send_media_attachment
    _serialize_quoted_id = MainWindow._serialize_quoted_id
    _check_wa_connection_closed = MainWindow._check_wa_connection_closed


def test_a_document_refused_for_its_size_says_so(monkeypatch, tmp_path):
    """The media path answers the same refusal the same way."""
    patch_main_global(monkeypatch, "api_post", lambda *a, **k: _Response(
        201, {"status": "success", "response": [
            {"error": "send-file failed: File size 120 MB exceeds the upload limit of "
                      "100 MB for document files", "ack": 0}]}))
    doc = tmp_path / "report.pdf"
    doc.write_bytes(b"%PDF-1.4")
    stub = _MediaStub()
    stub.i18n = types.SimpleNamespace(t=lambda key: f"<{key} {{max_mb}}>")

    result = stub.send_media_attachment("551199990001@s.whatsapp.net", str(doc), "document")

    assert result == {"ok": False, "retry": False, "error": "<media_too_large 100>"}
