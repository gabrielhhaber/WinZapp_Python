"""Writing a message row on a worker, without bringing back a deleted message.

Inserts run on MainWindow's message pool, which also downloads media: with its
workers busy an insert can wait a minute. Deletes have a writer of their own
(ordered_db_writes.py). So a message deleted in between could be deleted in the
database before its row was there, and the row then stayed for good: gone from
the screen, back at the next start.
"""
import logging

from core.ordered_db_writes import deleted_since, deletes_so_far, submit_db_write
from core.server_event_journal import op_delete_message


def delete_again_if_deleted(window, before, jid, message):
    """Worker, right after writing *message*: *before* is deletes_so_far(), taken
    when the write was asked for. Asked after the write, because a delete that
    comes later than this question finds the row by itself."""
    if deleted_since(window, before, jid, message):
        submit_db_write(window, op_delete_message(
            [jid], (message.get("key") or {}).get("id")))


def store_message_in_background(window, jid, message, where, preserve_stars=False):
    """GUI thread: write *message* (a new row, or a changed one) under *jid* and
    return the Future. *where* names the caller in the log. *preserve_stars*
    keeps the flags of a stored copy (MessageStarsMixin)."""
    before = deletes_so_far(window)

    def write():
        try:
            if preserve_stars and "_star_remote" in message:
                window._insert_message_preserving_stars(jid, message)
            else:
                window.db.insert_message(jid, message)
        except Exception as exc:
            logging.error("[%s] Failed to store message: %s", where, exc)
            return
        delete_again_if_deleted(window, before, jid, message)

    return window._msg_bg_executor.submit(write)
