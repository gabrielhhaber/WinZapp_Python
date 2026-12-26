"""Sends that certainly did not go out, told apart from the unconfirmed ones.

"Not confirmed" is for a send that may have reached WhatsApp. Two failures used
to be told the same way although nothing was sent:

- WhatsApp answered with a refusal. The Neonize bridge says it as 409
  ``send_refused`` with the server's error number; WPPConnect as a negative ACK
  (core/send_contract.py, reason "rejected"). Sending the same message at another
  address, or without its quote, gets the same answer, so no fallback applies.
- The connection to WinZapp's own server was never made.
"""

import requests

#: `reason` of the failure dict the senders hand to the message queue.
REFUSED = "refused"

_NO_CONNECTION = ("NewConnectionError", "Failed to establish a new connection")


def refusal(i18n, code) -> dict:
    """The failure dict of a send WhatsApp refused with error `code`."""
    return {"ok": False, "retry": False, "reason": REFUSED,
            "error": i18n.t("send_refused_error").format(code=code)}


def refused_response(response, window):
    """`refusal` (in `window`'s language) when the bridge's answer is one, else None."""
    if response.status_code != 409:
        return None
    try:
        body = response.json()
    except (ValueError, TypeError):
        return None
    if not isinstance(body, dict) or body.get("code") != "send_refused":
        return None
    return refusal(window.i18n, body.get("serverError") or "?")


def never_connected(exc) -> bool:
    """True when the request did not leave: no connection was opened."""
    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return True
    return (isinstance(exc, requests.exceptions.ConnectionError)
            and any(mark in str(exc) for mark in _NO_CONNECTION))


class UnconfirmedStreak:
    """Whether to say that nothing sent lately was confirmed.

    A linked account whose sends all end unconfirmed is not waiting for the
    connection: each message says "may still be delivered" and none is, with no
    hint of what to do (issue 1091). After LIMIT in a row, the user is told
    once; a confirmed send starts over."""

    LIMIT = 3

    def __init__(self):
        self._count = 0

    def unconfirmed(self) -> bool:
        """Counts one; True only for the one that reaches LIMIT."""
        self._count += 1
        return self._count == self.LIMIT

    def confirmed(self) -> None:
        self._count = 0


def streak_of(window) -> UnconfirmedStreak:
    """The window's own streak, made on first use."""
    streak = getattr(window, "_send_unconfirmed_streak", None)
    if streak is None:
        streak = window._send_unconfirmed_streak = UnconfirmedStreak()
    return streak
