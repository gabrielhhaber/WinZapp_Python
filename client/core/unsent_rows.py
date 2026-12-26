"""Own messages WhatsApp has not taken: found by their local id, marked with how
the send ended, and kept when their conversation is read again.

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


def rows_to_keep(resident, page, whole) -> list:
    """The rows of *resident* that *page*, read from the database to replace it,
    has to keep: the failed and unconfirmed ones it does not hold.

    *whole*: the page is everything stored. When it is not, a row older than the
    page stays out: it would sit right above messages it is not next to."""
    ids = {(m.get("key") or {}).get("id") for m in page}
    oldest = 0 if whole or not page else min(message_seconds(m) for m in page)
    return [m for m in resident
            if isinstance(m, dict) and needs_resend(m) and is_unsent(m)
            and (m.get("key") or {}).get("id") not in ids and message_seconds(m) >= oldest]
