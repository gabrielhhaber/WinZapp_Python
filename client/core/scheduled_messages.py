"""WhatsApp scheduled messages: a text, a photo or a video sent to a chat
later, between 10 minutes and 14 days ahead, at most 30 pending per chat.
WhatsApp Web itself schedules nothing else (WAWebScheduledMsgConstants.
SCHEDULABLE_MEDIA_TYPES is image and video; audio, documents and stickers are
refused client side), so the other kinds are not offered.

WhatsApp Web does the scheduling in the client (the message is encrypted
and handed to the server with a key it only reveals at the time). Both engines
answer these routes (WPPConnect: api_patches controller/scheduleController.ts;
Neonize: neonize_bridge/scheduled_messages.py):

* ``schedule-message`` {phone, message, scheduledTime (epoch seconds)} -> {id};
  for a photo or video also {base64, filename, mimetype, type ("image" |
  "video")}, the message being its caption;
* ``scheduled-messages`` {phone} -> [{id, text (the caption of a media),
  kind ("text" | "image" | "video"), scheduledTime, status ("pending" |
  "failed")}];
* ``unschedule-message`` {phone, messageId}.

The message itself arrives at the time as an ordinary message, so nothing in
the message pipeline changes. Pure functions first (tests/test_scheduled_messages.py);
the HTTP calls at the bottom.
"""

import base64
import mimetypes
import os

from core.api_client import account_endpoint, api_post
from core.events import _int, format_moment, moment_options, time_skipped
from core.locale_format import moment_text, regional_pattern
from core.message_time import timestamp_seconds
from core.time_choices import time_format

#: WhatsApp Web's limits (AB props "scheduled_messages_window_duration_*_seconds"
#: and WAWebScheduledMsgConstants), read over CDP on 2026-12-06.
MIN_SECONDS = 600
MAX_SECONDS = 14 * 24 * 3600
MAX_PER_CHAT = 30

#: What WhatsApp Web lets be scheduled besides text (SCHEDULABLE_MEDIA_TYPES),
#: by file extension. A GIF is left out: WhatsApp sends it as a looping video.
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")
VIDEO_EXTENSIONS = (".mp4", ".mov", ".3gp", ".m4v")
#: The request carries the file as base64 inside a JSON body the servers cap
#: at 50 MB; 30 MB of file is about 40 MB of base64.
MAX_MEDIA_BYTES = 30 * 1024 * 1024

#: Chats one scheduling may reach: five, like a forward (forward_limit.py), so
#: the same message is never sent to a long list in one go.
MAX_TARGETS = 5

#: The engine's error codes the user is told about in their own words.
ERROR_KEYS = {
    "schedule_out_of_window": "schedule_error_window",
    "schedule_limit": "schedule_error_limit",
    "schedule_unavailable": "schedule_error_unavailable",
    "chat_not_found": "schedule_error_unavailable",
    "schedule_media_unsupported": "schedule_media_unsupported",
    "schedule_media_too_large": "schedule_media_too_large",
}


def default_when(now) -> int:
    """The time a new scheduled message is offered with: the next full hour
    that is at least the minimum away."""
    when = (int(now) // 3600 + 1) * 3600
    return when if when - int(now) >= MIN_SECONDS else when + 3600


def media_kind(path) -> str:
    """"image" or "video" for a file WhatsApp can schedule, else ""."""
    ext = os.path.splitext(str(path or ""))[1].lower()
    if ext in IMAGE_EXTENSIONS:
        return "image"
    return "video" if ext in VIDEO_EXTENSIONS else ""


def attachment_problem(path, size=None) -> str:
    """The i18n key of what is wrong with a file to schedule, or ""."""
    if not media_kind(path):
        return "schedule_media_unsupported"
    if size is None:
        try:
            size = os.path.getsize(path)
        except OSError:
            return "schedule_media_unsupported"
    return "schedule_media_too_large" if size > MAX_MEDIA_BYTES else ""


def in_window(when, now) -> bool:
    """True when WhatsApp accepts a message scheduled for *when*, asked at *now*."""
    return MIN_SECONDS <= when - int(now) <= MAX_SECONDS


def validate(text, when, now, attachment=None) -> str:
    """The i18n key of what is wrong with a message to schedule, or "".
    A photo or video may go without a caption."""
    if attachment:
        problem = attachment_problem(attachment)
        if problem:
            return problem
    elif not str(text or "").strip():
        return "schedule_text_required"
    if not when:
        return "schedule_date_invalid"
    if not in_window(when, now):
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
        kind = item.get("kind")
        out.append({
            "id": str(item["id"]),
            "text": str(item.get("text") or ""),
            "kind": kind if kind in ("image", "video") else "text",
            "scheduledTime": _int(item.get("scheduledTime")),
            "status": "failed" if item.get("status") == "failed" else "pending",
        })
    return sorted(out, key=lambda i: i["scheduledTime"])


def item_text(item, i18n) -> str:
    """What a pending message says: its text, or for a photo or video what
    it is, then its caption."""
    text = item.get("text") or ""
    kind = item.get("kind")
    if kind == "image":
        label = i18n.t("schedule_kind_image")
    elif kind == "video":
        label = i18n.t("schedule_kind_video")
    else:
        return text
    return f"{label}. {text}" if text else label


def row_text(item, i18n, settings=None) -> str:
    """One line of the list: when, then the text; a failed one says so. The time
    is in the Regional format, or in the clock *settings* choose for scheduling
    (core/time_choices.py), so it reads as it was picked."""
    when = timestamp_seconds(item.get("scheduledTime"))
    day = moment_text(when, i18n, "date")
    hour = format_moment(when, "", time_format(settings, regional_pattern(i18n.t, "time")))[1]
    line = i18n.t("schedule_row").format(date=day, time=hour, text=item_text(item, i18n))
    if item.get("status") == "failed":
        line += ". " + i18n.t("schedule_row_failed")
    return line


def date_text(seconds, date_fmt) -> str:
    """The date of *seconds* in the format of the field."""
    return format_moment(seconds, date_fmt, "")[0]


def when_options(date_text, date_fmt, clock, tz=None):
    """Every moment that the date and *clock* can mean, earliest first: none when the
    date does not read or the clock skipped that time, two when it was shown twice."""
    if clock is None:
        return []
    return moment_options(date_text, "%02d:%02d" % clock, date_fmt, "%H:%M", tz)


def when_skipped(date_text, date_fmt, clock) -> bool:
    """Whether the date reads and the picked time does not exist on it (the clocks went forward)."""
    return clock is not None and time_skipped(date_text, "%02d:%02d" % clock, date_fmt, "%H:%M")


# ------------------------------------------------------------------ HTTP
def _post(connection, endpoint, payload, timeout=45):
    url, headers = account_endpoint(connection, endpoint)
    response = api_post(url, json=payload, headers=headers, timeout=timeout)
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


def media_fields(path) -> dict:
    """The request fields of a photo or video file."""
    with open(path, "rb") as handle:
        data = handle.read()
    return {"base64": base64.b64encode(data).decode("ascii"),
            "filename": os.path.basename(path),
            "mimetype": mimetypes.guess_type(path)[0] or "",
            "type": media_kind(path)}


def schedule(connection, chat_jid, text, when, attachment=None) -> str:
    """Schedule *text* (or the photo or video at *attachment*, with *text* as
    its caption) for *when*; the id of the pending message ("" if unknown)."""
    payload = {"phone": chat_jid, "message": text, "scheduledTime": int(when)}
    if attachment:
        payload.update(media_fields(attachment))
    body = _post(connection, "schedule-message", payload, 180 if attachment else 45)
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


def schedule_many(connection, targets, text, when, schedule_fn=None, attachment=None):
    """Schedule *text* in each chat of *targets* (a list of (jid, name)), one
    after the other. Returns ``(done, failed)``: how many worked and the
    (name, reason) of those that did not. One chat failing never stops the rest."""
    schedule_fn = schedule_fn or schedule
    if not targets_within_limit(targets):
        raise ValueError("schedule_too_many_chats")
    done, failed = 0, []
    for jid, name in targets:
        try:
            if attachment:
                schedule_fn(connection, jid, text, when, attachment)
            else:
                schedule_fn(connection, jid, text, when)
            done += 1
        except Exception as exc:
            failed.append((name, str(exc)))
    return done, failed
