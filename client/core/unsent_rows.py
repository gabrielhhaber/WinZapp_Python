"""Own messages WhatsApp has not taken: found by their local id, marked with how
the send ended, and kept when their conversation is read again or cut to its newest messages.

Such a row lives in memory only: it has no WhatsApp id and is written to
messages.db when one arrives. Opening a chat replaces its records with a page of
the database, so a send that failed or was never confirmed disappeared with it,
and with the row went the only way to send it again. Nothing is retried after
an answer that proves nothing (core/send_refusal.py), so that row is all the
user has.
"""

from core.message_resend import needs_resend
from core.message_time import message_seconds
from core.transcription.stored import is_unsent


def _records(chat) -> list:
    return list(((chat.get("messages") or {}).get("messages") or {}).get("records") or [])


def row_by_local_id(chats, local_id):
    """(chat jid, record) of the message queued as *local_id*, or None."""
    if not local_id:
        return None
    for jid, chat in list((chats or {}).items()):
        for record in _records(chat):
            if record.get("_local_id") == local_id:
                return jid, record
    return None


def confirmed_row(chats, local_id):
    """The record of *local_id* when its echo already gave it WhatsApp's id, or
    None: whatever the answer of its send says, it was delivered."""
    found = row_by_local_id(chats, local_id)
    return found[1] if found and not is_unsent(found[1]) else None


def _nowhere_else(record) -> bool:
    return isinstance(record, dict) and needs_resend(record) and is_unsent(record)


def rows_to_keep(resident, page) -> list:
    """The rows of *resident* that *page*, read from the database to replace it,
    has to keep: the failed and unconfirmed ones it does not hold.

    One older than the page stays too, right above it, although the messages in
    between are not loaded yet: they go below it when they are
    (page_goes_below()). Left out, it was lost."""
    ids = {(m.get("key") or {}).get("id") for m in page}
    return [m for m in resident
            if _nowhere_else(m) and (m.get("key") or {}).get("id") not in ids]


def page_goes_below(rows, page) -> bool:
    """Whether a *page* of older messages belongs below one of these *rows*, so
    that putting it at the top would leave the conversation out of order."""
    newest = max((message_seconds(m) for m in page), default=0)
    return any(_nowhere_else(m) and message_seconds(m) < newest for m in rows)


def drop_oldest(records, count) -> None:
    """Drop the first *count* of *records*, except what no database has."""
    records[:count] = [m for m in records[:count] if _nowhere_else(m)]
