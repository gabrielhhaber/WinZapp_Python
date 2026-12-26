"""Own messages WhatsApp has not taken: found by their local id, marked with how
the send ended, and kept when their conversation is read again or cut to its
newest messages.

Such a row lives in memory only: it has no WhatsApp id and is written to
messages.db when one arrives (memory_only(), which the database asks: a sync
writes every record its chat holds, and wrote these as "sending").
Older versions, and the first alphas of 3.1, did store them, so a page may still
hold such a copy. Opening a chat replaces its records with a page of the
database, so a send that failed or was never confirmed disappeared with it, and
with the row went the only way to send it again. Nothing is retried after an
answer that proves nothing (core/send_refusal.py), so that row is all the user
has.
"""

from core.message_resend import needs_resend
from core.message_time import message_seconds
from core.send_refusal import wire_text
from core.transcription.stored import is_unsent


#: On an unsent row: the id of the copy of it that a sync brought.
DELIVERED_ID = "_delivered_id"

#: How far the PC's clock, which dates an unsent row, may be ahead of WhatsApp's.
_CLOCK_SLACK = 300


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


def memory_only(record) -> bool:
    """Whether *record* is never written to messages.db: it has no WhatsApp id.
    A reply refused because its quote is missing is, on purpose: its text is the
    draft the user can restore (core/reply_failure.py)."""
    return is_unsent(record) and not record.get("_reply_quote_missing")


def claim_delivered(fetched, resident, sent_ids=()) -> dict:
    """The unconfirmed rows of *resident* that *fetched*, messages from the
    server, shows were delivered, as {local id: WhatsApp id}: they are to be left
    out, and settled with settle_claimed() (core/message_insert.py).

    A sync can bring a message before its echo, which then finds its id already
    there and claims nothing (unconfirmed_text_row()). Same rule: only a text,
    by its text, and each message claims one row. It has to be new here (in no
    row, and not in *sent_ids*, the ids other sends were answered with) and not
    older than the row, or an old "ok" would pass for the one just written.

    A row still being sent keeps the id it was claimed by, for the answer of its
    send to settle it (delivered_id())."""
    waiting = [r for r in resident if isinstance(r, dict) and r.get("_local_id") and is_unsent(r)
               and (r.get("_local_pending") or r.get("_send_unconfirmed"))]
    if not waiting:
        return {}
    taken = {(r.get("key") or {}).get("id") for r in resident if isinstance(r, dict)}
    taken.update(sent_ids, (r.get(DELIVERED_ID) for r in waiting))
    for message in sorted(fetched, key=message_seconds):
        key = message.get("key") or {}
        text = wire_text(message)
        if not (key.get("fromMe") and text) or key.get("id") in taken:
            continue
        row = next((r for r in waiting if not r.get(DELIVERED_ID) and wire_text(r) == text
                    and message_seconds(message) >= message_seconds(r) - _CLOCK_SLACK), None)
        if row is not None:
            row[DELIVERED_ID] = key.get("id")
            taken.add(key.get("id"))
    return {r["_local_id"]: r[DELIVERED_ID] for r in waiting if r.get(DELIVERED_ID) and r.get("_send_unconfirmed")}


def delivered_id(chats, local_id):
    """(chat jid, WhatsApp id) of the copy a sync brought of the message queued
    as *local_id*, or None."""
    found = row_by_local_id(chats, local_id)
    return (found[0], found[1][DELIVERED_ID]) if found and found[1].get(DELIVERED_ID) else None


def drop_synced_copy(chats, jid, message_id) -> None:
    """Leave only the row being settled: the copy a sync brought of it goes, and
    leaves the row what only the server knows: the author's address a quote needs
    in a group, the time, and how far the message got."""
    records = (((chats.get(jid) or {}).get("messages") or {}).get("messages") or {}).get("records") or []
    copy = next((r for r in records if (r.get("key") or {}).get("id") == message_id), None)
    row = next((r for r in records if r.get(DELIVERED_ID) == message_id), None)
    if copy is None or row is None:
        return
    if copy["key"].get("participant"):
        row["key"]["participant"] = copy["key"]["participant"]
    row.update({k: copy[k] for k in ("messageTimestamp", "status", "MessageUpdate") if copy.get(k)})
    records[:] = [r for r in records if r is not copy]


def _nowhere_else(record) -> bool:
    return isinstance(record, dict) and needs_resend(record) and is_unsent(record)


def page_with_unsent(resident, page) -> list:
    """*page*, read from the database to replace *resident*, with the failed and
    unconfirmed rows of it. A stored copy of a row of this session, under its
    local id, gives way to the row: the copy still says "sending".

    One older than the page stays too, right above it, although the messages in
    between are not loaded yet: they go below it when they are
    (page_goes_below()). Left out, it was lost."""
    own = {m["_local_id"]: m for m in resident if isinstance(m, dict) and m.get("_local_id")}
    ids = {(m.get("key") or {}).get("id") for m in page}
    rows = []
    for message in page:
        mid = (message.get("key") or {}).get("id")
        row = own.get(mid)
        if row is None:
            rows.append(message)
        elif row["key"].get("id") == mid or row["key"].get("id") not in ids:
            rows.append(row)
    return rows + [m for m in resident
                   if _nowhere_else(m) and (m.get("key") or {}).get("id") not in ids]


def page_goes_below(rows, page) -> bool:
    """Whether a *page* of older messages belongs below one of these *rows*, so
    that putting it at the top would leave the conversation out of order."""
    newest = max((message_seconds(m) for m in page), default=0)
    return any(_nowhere_else(m) and message_seconds(m) < newest for m in rows)


def drop_oldest(records, count) -> None:
    """Drop the first *count* of *records*, except what no database has."""
    records[:count] = [m for m in records[:count] if _nowhere_else(m)]
