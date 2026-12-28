"""Reads that must not bring back a message whose delete is still waiting.

A delete leaves memory at once and the database later (ordered_db_writes.py).
Until then, or for the rest of the session if the database refuses it, the row
is still stored, so whatever reads messages from the database would show it, or
put it back in the conversation. Every such read goes through one of these.

The rule is the same for all: look at what is waiting BEFORE reading. A change
that is written between the two is already gone from what was read; one that is
asked for after the read is applied to memory by its own handler.

Nothing here touches the window or logs an id.
"""
import logging

from core.ordered_db_writes import hide_pending_deletes, pending_snapshot

# How many extra rows a page may read to make up for the hidden ones. The page
# is read and decrypted on the window's thread, so it cannot follow a delete of
# any size.
MAX_EXTRA_ROWS = 1000


def extra_rows(snapshot, jid) -> int:
    """How many more rows a page of *jid* has to read, so that the ones a
    waiting delete hides do not leave it empty or short."""
    waiting = sum(len(t.ids) for t in snapshot if jid in t.jids)
    return min(waiting, MAX_EXTRA_ROWS)


def older_page(snapshot, jid, rows, loaded, limit) -> list:
    """The rows (newest first) of a page of older messages read with
    extra_rows(): without the hidden ones, nor the ones already *loaded* that
    the longer page reached again, and no longer than *limit*."""
    if not snapshot or not rows:
        return rows or []
    known = {(m.get("key") or {}).get("id") for m in loaded if isinstance(m, dict)}
    return [m for m in hide_pending_deletes(snapshot, jid, rows)
            if (m.get("key") or {}).get("id") not in known][:limit]


def hide_pending_pairs(snapshot, rows):
    """hide_pending_deletes() for ``(jid, message)`` rows of several chats."""
    if not snapshot or not rows:
        return rows
    return [(jid, msg) for jid, msg in rows
            if not any(t.hides(jid, msg) for t in snapshot)]


def stored_message(mw, jid, message_id):
    """One stored message by id, or None when it is not there or is about to go."""
    snapshot = pending_snapshot(mw)
    message = mw.db.get_message_by_id(jid, message_id)
    if not message:
        return None
    return message if hide_pending_deletes(snapshot, jid, [message]) else None


def hide_pending_in_chats(snapshot, chats) -> list:
    """Take the waiting deletes out of what the start of WinZapp loaded.

    Returns the chats whose preview was one of those messages: the caller
    recomputes it from the records that are left."""
    stale = []
    if not snapshot:
        return stale
    for jid, chat in chats.items():
        try:
            box = (chat.get("messages") or {}).get("messages") or {}
            records = box.get("records")
            if records:
                box["records"] = hide_pending_deletes(snapshot, jid, records)
            last = chat.get("lastMessage")
            if isinstance(last, dict) and any(t.hides(jid, last) for t in snapshot):
                stale.append(jid)
        except Exception as exc:        # this chat only: the others are still filtered
            logging.warning("[pending-deletes] a chat was not filtered: %s", type(exc).__name__)
    return stale


def hide_pending_at_start(mw, snapshot) -> None:
    """`hide_pending_in_chats` for the chats just loaded, and their previews.
    One malformed record must not stop the window from opening."""
    for jid in hide_pending_in_chats(snapshot, mw.chats):
        try:
            mw._recompute_chat_last_message(jid, persist=False)
        except Exception as exc:
            logging.warning("[pending-deletes] a preview was not redone: %s", type(exc).__name__)


class PendingDeleteGuard:
    """For a scan that reads page after page: what is waiting is looked at
    again before each page, and a page keeps its length (an empty one ends the
    scan), so the hidden rows are asked about one by one."""

    def __init__(self, mw):
        self._mw, self._snapshot = mw, ()

    def reading(self, read_page):
        def read(*args):
            self._snapshot = pending_snapshot(self._mw)
            return read_page(*args)
        return read

    def hides(self, jid, message) -> bool:
        return any(t.hides(jid, message) for t in self._snapshot)
