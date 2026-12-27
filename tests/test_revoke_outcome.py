"""What a bridge's answer to a revoke proves, and what it does not."""

import json

import pytest

from core.revoke_outcome import RevokeOutcome, as_outcome, classify_revoke_response


def _answer(response):
    return json.dumps({"status": "success", "response": response})


@pytest.mark.parametrize("response", [
    {"deleted": 1},                                                    # Neonize
    {"id": "x", "sendMsgResult": "OK", "isRevoked": True, "isDeleted": False},   # WPPConnect
    [{"sendMsgResult": "OK", "isRevoked": True}],
])
def test_an_accepted_request(response):
    assert classify_revoke_response(200, _answer(response)) is RevokeOutcome.ACCEPTED


@pytest.mark.parametrize("response", [
    # WPPConnect answers 200 for what it could only delete for the account
    {"sendMsgResult": "OK", "isRevoked": False, "isDeleted": True},
    {"sendMsgResult": "ERROR_UNKNOWN", "isRevoked": True},
    {"sendMsgResult": "ERROR_EXPIRED", "isRevoked": False},
    [{"sendMsgResult": "OK", "isRevoked": True}, {"sendMsgResult": "OK", "isRevoked": False}],
])
def test_a_200_that_did_not_revoke_is_a_refusal(response):
    assert classify_revoke_response(200, _answer(response)) is RevokeOutcome.REFUSED


@pytest.mark.parametrize("status", [400, 403, 404, 500, 503])
def test_an_error_status_is_a_refusal(status):
    assert classify_revoke_response(status, "{}") is RevokeOutcome.REFUSED


@pytest.mark.parametrize("body", ["", "not json", "[]", "null"])
def test_an_unreadable_body_of_a_200_is_still_an_accepted_request(body):
    assert classify_revoke_response(200, body) is RevokeOutcome.ACCEPTED


def test_only_an_accepted_request_is_truthy_and_bools_are_understood():
    assert RevokeOutcome.ACCEPTED and not RevokeOutcome.REFUSED and not RevokeOutcome.UNKNOWN
    assert as_outcome(True) is RevokeOutcome.ACCEPTED
    assert as_outcome(False) is RevokeOutcome.REFUSED
    assert as_outcome(RevokeOutcome.UNKNOWN) is RevokeOutcome.UNKNOWN
