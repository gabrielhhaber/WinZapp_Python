"""Refusal responses in the format the WinZapp client recognizes.

The real server (WPPConnect) has fixed formats for the refusals the client
handles on its own; a generic error ("status":"error") is not recognized:

* no connection: HTTP 404 `{"response": null, "status": "Disconnected", ...}`
  (middleware statusConnection.ts). This is what makes the client pause the
  queue, not try the @c.us address of a @lid destination, and leave the
  message queued instead of giving the send up for lost
  (main_window/sending.py `_check_wa_connection_closed`,
  core/message_edit.py `response_not_sent`).
* missing quote: HTTP 500 with `code: quoted_message_not_found`
  (api_patches/src/util/quotedMessagePreflight.ts, core/reply_failure.py): only
  this way does the client know nothing was sent and put the text back in the
  field.
* send refused before leaving, or by WhatsApp's server (`send_failed`): HTTP
  409 (core/send_refusal.py). A 500 reads as "may be
  on its way" (core/send_contract.py send_failure_is_ambiguous).
* edit refused before sending: the body carries "Cannot edit this message"
  (main_window/message_actions.py).

Pure functions over aiohttp, tested in test_responses.py. None of them touches
neonize.
"""
import re

from aiohttp import web

import muse

#: the text the real server sends along with Disconnected. It stays in
#: Portuguese on purpose: the client recognizes it
#: (main_window/backfill.py) and the real server's middleware sends exactly it.
DISCONNECTED_MESSAGE = "A sessão do WhatsApp não está ativa."

#: the client looks for this snippet in the body (main_window/message_actions.py)
EDIT_REFUSED_TEXT = "Cannot edit this message"


#: whatsmeow's answer to a message the server did not take, with its number
_SERVER_REFUSED = re.compile(r"server returned error (\d+)", re.I)


def connected(s):
    """Does the session have a neonize client and is it CONNECTED?"""
    return s.client is not None and s.status == "CONNECTED"


def error(message, status=500, code=None):
    """The routes' plain refusal, with `code` when the client tells it apart. A
    route whose message could carry a phone number, a name or a channel id
    answers by a static code alone instead (its own `error`)."""
    body = {"status": "error", "message": str(message)}
    if code:
        body["code"] = code
    return web.json_response(body, status=status)


def disconnected():
    """404 Disconnected, like the real server's statusConnection middleware."""
    return web.json_response(
        {"response": None, "status": "Disconnected", "message": DISCONNECTED_MESSAGE},
        status=404)


def without_connection(s):
    """The Disconnected response if the session is not connected, else None."""
    return None if connected(s) else disconnected()


def missing_quote():
    """500 telling the client the quote does not exist and that NOTHING was sent
    (reply_failure.quote_missing_before_send requires each of these fields)."""
    return web.json_response(
        {"status": "error", "code": "quoted_message_not_found",
         "stage": "quote_resolution", "sendAttempted": False}, status=500)


def send_failure(error):
    """(HTTP status, JSON body) of a send that raised `error`, for the routes
    whose client tells the two apart (text, media, voice, polls, statuses,
    forwards): 409 when the message was refused before anything left (Muse's
    missing secret, muse.py) or when WhatsApp's server answered it with an error
    (whatsmeow's ErrServerReturnedError: nobody receives it), 500 when it may be
    on its way."""
    body = {"status": "error", "message": str(error)}
    if muse.is_missing_secret(error):
        return 409, {**body, "code": "muse_secret_missing", "sendAttempted": False}
    refused = _SERVER_REFUSED.search(str(error))
    if refused:
        return 409, {**body, "code": "send_refused", "serverError": int(refused.group(1))}
    return 500, body


def send_failed(error):
    status, body = send_failure(error)
    return web.json_response(body, status=status)


def edit_refused(reason):
    """Edit refusal that the client knows happened before anything was sent;
    `reason` (not_mine, not_stored,
    outside_window, broadcast_copy) only helps reading the log."""
    return web.json_response(
        {"status": "error", "message": EDIT_REFUSED_TEXT, "reason": reason},
        status=400)
