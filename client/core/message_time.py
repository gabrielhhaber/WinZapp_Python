"""A WhatsApp timestamp, whatever unit and field it arrived in.

`t` comes from WhatsApp Web in seconds while a stored message's
messageTimestamp is occasionally a millisecond value (several local paths have
written one); comparing the two raw makes the local side look impossibly newer,
which is the direction that silently skips a chat (core/incremental_sync.py) or
keeps an unread count forever (main_window/message_rules.py, issue #173).

A leaf module, so the core and the window share one rule without an import
cycle. A fractional time (contact_presence.py, message_edit.py,
backlog_flood.py) and one that may be in microseconds (the calls of
websocket_client.py) have rules of their own and stay where they are.
"""

#: The threshold is the one that cannot be ambiguous: 1e12 seconds is the year
#: 33658, so anything above it is milliseconds.
MILLISECONDS_ABOVE = 1_000_000_000_000


def in_seconds(ts):
    """An integer timestamp in seconds. Only the unit is settled here: what is
    not a number raises, for a caller that has its own answer for that."""
    return ts // 1000 if ts > MILLISECONDS_ABOVE else ts


def timestamp_seconds(value) -> int:
    """A timestamp in whole seconds, 0 for one that is missing or unreadable."""
    try:
        return in_seconds(int(value or 0))
    except (TypeError, ValueError):
        return 0


def _first_time(message):
    return message.get("messageTimestamp") or message.get("timestamp") or message.get("t")


def message_timestamp(message) -> int:
    """The timestamp of a message record, whichever key it arrived under, in the
    unit it was stored in; 0 when it has none."""
    if not isinstance(message, dict):
        return 0
    try:
        return int(_first_time(message) or 0)
    except (TypeError, ValueError):
        return 0


def message_seconds(message) -> int:
    """message_timestamp() in seconds."""
    return in_seconds(message_timestamp(message))
