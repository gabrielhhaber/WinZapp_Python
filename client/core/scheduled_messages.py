"""WhatsApp scheduled messages: a text sent to a chat later, between 10
minutes and 14 days ahead, at most 30 pending per chat.

WhatsApp Web does the scheduling in the client (the message is encrypted
and handed to the server with a key it only reveals at the time). Both engines
answer these routes (WPPConnect: api_patches controller/scheduleController.ts;
Neonize: neonize_bridge/scheduled_messages.py):

* ``schedule-message`` {phone, message, scheduledTime (epoch seconds)} -> {id};
* ``scheduled-messages`` {phone} -> [{id, text, scheduledTime, status
  ("pending" | "failed")}];
* ``unschedule-message`` {phone, messageId}.

The message itself arrives at the time as an ordinary message, so nothing in
the message pipeline changes. Pure functions first (tests/test_scheduled_messages.py);
the HTTP calls at the bottom.
"""

from core.api_client import api_post
from core.events import _int, format_moment, parse_moment

#: WhatsApp Web's limits (AB props "scheduled_messages_window_duration_*_seconds"
#: and WAWebScheduledMsgConstants), read over CDP on 2026-12-06.
MIN_SECONDS = 600
MAX_SECONDS = 14 * 24 * 3600
MAX_PER_CHAT = 30

#: Chats one scheduling may reach: five, like a forward (forward_limit.py), so
#: the same message is never sent to a long list in one go.
MAX_TARGETS = 5

#: The engine's error codes the user is told about in their own words.
ERROR_KEYS = {
    "schedule_out_of_window": "schedule_error_window",
    "schedule_limit": "schedule_error_limit",
    "schedule_unavailable": "schedule_error_unavailable",
    "chat_not_found": "schedule_error_unavailable",
}


def default_when(now) -> int:
    """The time a new scheduled message is offered with: the next full hour
    that is at least the minimum away."""
    when = (int(now) // 3600 + 1) * 3600
    return when if when - int(now) >= MIN_SECONDS else when + 3600


def validate(text, when, now) -> str:
    """The i18n key of what is wrong with a message to schedule, or ""."""
    if not str(text or "").strip():
        return "schedule_text_required"
    if not when:
        return "schedule_date_invalid"
    if not MIN_SECONDS <= when - int(now) <= MAX_SECONDS:
        return "schedule_error_window"
    return ""


def error_key(code, fallback) -> str:
    """The i18n key that says why a request failed."""
    return ERROR_KEYS.get(str(code or ""), fallback)


def normalize(items) -> list:
    """The pending messages of a ``scheduled-messages`` answer, soonest first."""
    out = []
    for item in items or ():
        if not isinstance(item, dict) or not item.get("id"):
            continue
        out.append({
            "id": str(item["id"]),
            "text": str(item.get("text") or ""),
            "scheduledTime": _int(item.get("scheduledTime")),
            "status": "failed" if item.get("status") == "failed" else "pending",
        })
    return sorted(out, key=lambda i: i["scheduledTime"])


def row_text(item, i18n, date_fmt, time_fmt) -> str:
    """One line of the list: when, then the text; a failed one says so."""
    day, hour = format_moment(item.get("scheduledTime") or 0, date_fmt, time_fmt)
    line = i18n.t("schedule_row").format(date=day, time=hour, text=item.get("text") or "")
    if item.get("status") == "failed":
        line += ". " + i18n.t("schedule_row_failed")
    return line


def format_when(seconds, date_fmt, time_fmt):
    """(date text, time text) of *seconds* in the app's formats."""
    return format_moment(seconds, date_fmt, time_fmt)


def parse_when(date_text, time_text, date_fmt, time_fmt):
    """Seconds since the epoch of a date and a time typed in the app's formats, or None."""
    return parse_moment(date_text, time_text, date_fmt, time_fmt)


# ------------------------------------------------------------------ HTTP
def _post(connection, endpoint, payload, timeout=45):
    server, port, token = connection
    response = api_post(f"{server}:{port}/api/{token}/{endpoint}", json=payload,
                        headers={"Authorization": f"Bearer {token}"}, timeout=timeout)
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code == 404:
        raise ValueError("schedule_unavailable")        # an engine without these routes
    if response.status_code != 200 or not isinstance(body, dict):
        code = body.get("code") if isinstance(body, dict) else ""
        raise ValueError(code or f"http_{response.status_code}")
    return body


def schedule(connection, chat_jid, text, when) -> str:
    """Schedule *text* for *when*; the id of the pending message ("" if unknown)."""
    body = _post(connection, "schedule-message",
                 {"phone": chat_jid, "message": text, "scheduledTime": int(when)})
    answer = body.get("response")
    return str((answer or {}).get("id") or "") if isinstance(answer, dict) else ""


def list_pending(connection, chat_jid) -> list:
    body = _post(connection, "scheduled-messages", {"phone": chat_jid}, 20)
    answer = body.get("response")
    return normalize(answer if isinstance(answer, list) else [])


def unschedule(connection, chat_jid, message_id) -> None:
    _post(connection, "unschedule-message", {"phone": chat_jid, "messageId": message_id})


# ------------------------------------------------------------- several chats
def can_add_target(selected, jid) -> bool:
    """Whether ticking *jid* stays within :data:`MAX_TARGETS` (unticking always may)."""
    return jid in selected or len(selected) < MAX_TARGETS


def targets_within_limit(targets) -> bool:
    """Last check before scheduling: *targets* is a list of (jid, name)."""
    return 0 < len({jid for jid, _name in targets}) <= MAX_TARGETS


def schedule_many(connection, targets, text, when, schedule_fn=None):
    """Schedule *text* in each chat of *targets* (a list of (jid, name)), one
    after the other. Returns ``(done, failed)``: how many worked and the
    (name, reason) of those that did not. One chat failing never stops the rest."""
    schedule_fn = schedule_fn or schedule
    if not targets_within_limit(targets):
        raise ValueError("schedule_too_many_chats")
    done, failed = 0, []
    for jid, name in targets:
        try:
            schedule_fn(connection, jid, text, when)
            done += 1
        except Exception as exc:
            failed.append((name, str(exc)))
    return done, failed
