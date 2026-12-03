"""Which messages of a group have outlived its disappearing-messages timer.

WhatsApp deletes a temporary message on every device once the group's timer
has run out, but a message already received by WinZapp stays in its database
and on screen forever unless this module's answer is acted on. Pure logic, no
wx: the sweep that deletes (`main_window/expired_messages.py`) feeds it the
group's chat dict and its records.

A message is expired only when WinZapp can prove which timer governed it:

* the chat is a group (`@g.us`) with a timer greater than zero;
* the timer's setting time is known, and the message is not older than it,
  because a message sent before the timer was turned on never expires;
* `timestamp + timer` is not in the future;
* the message is delivered (not pending or failed) and not starred.

An unknown or zero timer, or an unknown setting time, expires nothing: a
missing value is never read as "temporary".
"""

from __future__ import annotations

from core.transcription.stored import is_unsent

#: Timers longer than this are not WhatsApp's (the longest it offers is 90 days).
_MAX_TIMER_SECONDS = 400 * 86400


def _seconds(value):
    """A timestamp in seconds, whether it was stored in seconds or in ms."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    value = int(value)
    return value // 1000 if value > 1_000_000_000_000 else value


def group_timer(chat):
    """(timer seconds, setting time in seconds) of a group chat dict, or None
    when it is not a group, has no timer, or its setting time is unknown."""
    if not isinstance(chat, dict):
        return None
    if not str(chat.get("remoteJid") or chat.get("id") or "").endswith("@g.us"):
        return None
    duration = chat.get("ephemeralDuration")
    if (isinstance(duration, bool) or not isinstance(duration, (int, float))
            or not 0 < duration <= _MAX_TIMER_SECONDS):
        return None
    stamp = _seconds(chat.get("ephemeralSettingTimestamp"))
    if stamp <= 0:
        return None
    return int(duration), stamp


def is_expired(msg, duration, stamp, now) -> bool:
    """Whether one message record has run out its group's timer."""
    if not isinstance(msg, dict):
        return False
    if msg.get("starred") or msg.get("_send_failed") or is_unsent(msg):
        return False
    if not (msg.get("key") or {}).get("id"):
        return False
    sent = _seconds(msg.get("messageTimestamp") or msg.get("timestamp"))
    return sent >= stamp and sent + duration <= now


def expired_messages(chat, records, now) -> list:
    """The records of *records* that expired in *chat* by *now* (seconds)."""
    timer = group_timer(chat)
    if timer is None:
        return []
    duration, stamp = timer
    return [m for m in records or () if is_expired(m, duration, stamp, now)]


def retain_setting(settings) -> bool:
    """Whether the person asked to keep temporary group messages after they
    expire (Settings > Storage). Off unless set."""
    storage = settings.get("storage") if isinstance(settings, dict) else None
    return bool(isinstance(storage, dict) and storage.get("retain_group_temporary_messages", False))


def remove_files(paths) -> int:
    """Delete each existing file of *paths*; a missing or locked one is skipped.
    Returns how many were deleted."""
    import os
    removed = 0
    for path in paths:
        try:
            if os.path.isfile(path):
                os.remove(path)
                removed += 1
        except OSError:
            pass
    return removed
