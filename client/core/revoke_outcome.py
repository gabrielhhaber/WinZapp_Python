"""What an answer to "delete for everyone" proves.

Neither bridge can say that the other devices deleted the message, and
WhatsApp does not tell a sender that a revoke failed. What can be told apart:

- ACCEPTED: the request was sent and accepted (WPPConnect answered that the
  message was revoked; Neonize's request was acknowledged by the server).
- REFUSED: an answer that says it was not done, or an error status. This
  includes WPPConnect answering 200 for a message it could only delete for the
  account (isRevoked false): that is not a delete for everyone.
- UNKNOWN: no answer (timeout, connection lost): the request may or may not
  have gone out. It is never repeated on its own.

Deleting for everyone is *confirmed* only by the revoke arriving back as an
event or in a sync; until then ACCEPTED is shown as "requested".
"""

import json
from enum import Enum


class RevokeOutcome(Enum):
    ACCEPTED = "accepted"
    REFUSED = "refused"
    UNKNOWN = "unknown"

    def __bool__(self) -> bool:
        return self is RevokeOutcome.ACCEPTED


def as_outcome(value) -> RevokeOutcome:
    """An outcome from what a bridge call returned (an outcome, or a bool)."""
    if isinstance(value, RevokeOutcome):
        return value
    return RevokeOutcome.ACCEPTED if value else RevokeOutcome.REFUSED


def classify_revoke_response(status_code: int, body_text: str = "") -> RevokeOutcome:
    """The outcome of a delete-message answer to a revoke request."""
    if status_code not in (200, 201):
        return RevokeOutcome.REFUSED
    try:
        body = json.loads(body_text) if body_text else {}
    except ValueError:
        return RevokeOutcome.ACCEPTED
    items = body.get("response") if isinstance(body, dict) else None
    for item in (items if isinstance(items, list) else [items]):
        if not isinstance(item, dict):
            continue
        if item.get("isRevoked") is False:
            return RevokeOutcome.REFUSED
        result = item.get("sendMsgResult")
        if result is not None and result != "OK":
            return RevokeOutcome.REFUSED
    return RevokeOutcome.ACCEPTED
