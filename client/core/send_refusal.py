"""Sends that certainly did not go out, told apart from the unconfirmed ones.

"Not confirmed" is for a send that may have reached WhatsApp. Two failures used
to be told the same way although nothing was sent:

- WhatsApp answered with a refusal. The Neonize bridge says it as 409
  ``send_refused`` with the server's error number; WPPConnect as a negative ACK
  (core/send_contract.py, reason "rejected"). Sending the same message at another
  address, or without its quote, gets the same answer, so no fallback applies.
- The connection to WinZapp's own server was never made.

What a failed answer means, and whether another address may be tried, is
decided here for every kind of message (text, voice, file, contact card, poll):
each sender had its own copy, and only the text's knew that a 5xx is never sent
again.
"""

import requests

from core.send_contract import send_failure_is_ambiguous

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


def not_accepted(i18n, exc) -> dict:
    """The failure dict of a 2xx answer accepted_message_id() did not take:
    WhatsApp's refusal with its number, else "not confirmed". Never sent again,
    it may be on the recipient's screen."""
    if getattr(exc, "reason", "") == "rejected":
        return refusal(i18n, exc.code)
    return {"ok": False, "error": i18n.t("send_not_confirmed_error"), "retry": False}


def legacy_address(response, window, remote_jid) -> str:
    """The number to try once after a send to an @lid was refused, or "".

    Only a definite refusal earns it: the chat may just not be loaded yet (the
    classic 400 "o número não existe"). After a 5xx the message may be on its
    way and a second attempt is a second message; with WhatsApp disconnected
    nothing would go out."""
    if not remote_jid.endswith("@lid") or send_failure_is_ambiguous(response.status_code):
        return ""
    phone = window._legacy_phone_for_send(remote_jid)
    return phone if phone and not window._check_wa_connection_closed(response) else ""


def failed_response(response, window, error, retry_refused=False) -> dict:
    """The failure dict of a send answered with an HTTP error, once no other
    address is left to try. `retry_refused`: a definite refusal is worth the
    queue's own retries (nothing was sent, so nothing can be duplicated)."""
    refused = refused_response(response, window)
    if refused:
        return refused
    if window._check_wa_connection_closed(response):
        # WhatsApp is down: the message was definitely NOT sent, so it stays
        # queued, but never retried in a loop while the connection is out
        # (see MessageQueue).
        return {"ok": False, "error": error, "retry": False, "disconnected": True}
    if send_failure_is_ambiguous(response.status_code):
        # Handed back as retryable, MessageQueue would send again a message that
        # may already be on its way. Dropped here, and the WebSocket echo
        # resolves the pending row if WhatsApp really delivered it.
        return {"ok": False, "error": error, "retry": False, "ambiguous": True}
    return {"ok": False, "error": error,
            "retry": retry_refused or response.status_code in (408, 429)}


def unconfirmed_text_row(records, echo):
    """The row an echo belongs to when it comes after its send was given up as
    "not confirmed", or None. Such a row is no longer a pending anchor (the
    echo of the next message would take it), so only the same text claims it:
    without this the message showed twice, once as not confirmed."""
    text = _wire_text(echo)
    if not text:
        return None
    return next((r for r in records if r.get("_send_unconfirmed") and r.get("_local_id")
                 and _wire_text(r) == text), None)


def _wire_text(msg) -> str:
    body = msg.get("message") or {}
    if msg.get("messageType") == "conversation":
        text = body.get("conversation")
    elif msg.get("messageType") == "extendedTextMessage":
        text = (body.get("extendedTextMessage") or {}).get("text")
    else:
        return ""
    return text if isinstance(text, str) else ""


def already_confirmed(chats, local_id) -> bool:
    """Whether the echo gave this pending message its real id before the answer
    of its send came: whatever that answer says, it was delivered."""
    for chat in list((chats or {}).values()):
        for record in list(chat.get("messages", {}).get("messages", {}).get("records", [])):
            if local_id and record.get("_local_id") == local_id:
                return (record.get("key") or {}).get("id") not in (None, "", local_id)
    return False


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
    once; a confirmed send, by its answer or by its echo, starts over."""

    LIMIT = 3

    def __init__(self):
        self.confirmed()

    def unconfirmed(self) -> None:
        self._count += 1

    def due(self) -> bool:
        """Whether the hint is still to be said. It stays due until `told`: the
        send that reached LIMIT may have ended while nothing could be spoken."""
        return self._count >= self.LIMIT and not self._told

    def told(self) -> None:
        self._told = True

    def confirmed(self) -> None:
        self._count, self._told = 0, False


def streak_of(window) -> UnconfirmedStreak:
    """The window's own streak, made on first use."""
    streak = getattr(window, "_send_unconfirmed_streak", None)
    if streak is None:
        streak = window._send_unconfirmed_streak = UnconfirmedStreak()
    return streak
