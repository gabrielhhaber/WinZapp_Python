"""Writing a message row on a worker, without bringing back a deleted message.

Inserts run on MainWindow's message pool, which also downloads media: with its
workers busy an insert can wait a minute. Deletes have a writer of their own
(ordered_db_writes.py). So a message deleted in between could be deleted in the
database before its row was there, and the row then stayed for good: gone from
the screen, back at the next start. A page being fetched has the same gap.
"""
import logging

from core.ordered_db_writes import deleted_since, deletes_so_far, submit_db_write
from core.remote_message_state import chat_aliases
from core.send_refusal import streak_of
from core.server_event_journal import op_delete_messages


def delete_again_if_deleted(window, before, jid, message):
    """Worker, right after writing *message*: *before* is deletes_so_far(), taken
    when the write was asked for. Asked after the write, because a delete that
    comes later than this question finds the row by itself."""
    delete_again_what_was_deleted(window, before, jid, [message])


def delete_again_what_was_deleted(window, before, jid, messages):
    """delete_again_if_deleted() for a page of messages."""
    ids = [(m.get("key") or {}).get("id") for m in messages
           if deleted_since(window, before, jid, m)]
    ids = [mid for mid in ids if mid]
    if ids:
        # every address: an @lid chat may be renamed to its number meanwhile
        submit_db_write(window, op_delete_messages(chat_aliases(window, jid), ids))


def without_deleted(window, before, jid, messages):
    """A page asked for when deletes_so_far() was *before*, without what was
    deleted while the answer was on its way: the answer still carries it, and it
    would come back to the screen as well as to the database."""
    return [m for m in messages if not deleted_since(window, before, jid, m)]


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


def forget_local_id(window, jid, local_id, message_id):
    """GUI thread: *message_id* is the message queued as *local_id*. A row stored
    under the local id (older versions wrote them, core/unsent_rows.py)
    becomes it, or goes when it is stored already: left there, a delivered
    message showed twice, once as unsent. Right in either order with its insert.

    Under the chat's other address it can only go: the message is stored under
    *jid*, and a rename there would leave the unsent content under its id."""
    if not local_id or not message_id or local_id == message_id:
        return
    jids = chat_aliases(window, jid)

    def write():
        for form in jids:
            try:
                if form == jid:
                    window.db.update_message_id(form, local_id, message_id)
                else:
                    window.db.delete_message(form, local_id)
            except Exception as exc:
                logging.warning("[send] could not drop a stored local id (%s)", type(exc).__name__)

    window._msg_bg_executor.submit(write)


def settle_claimed(window, jid, delivered):
    """GUI thread: the rows claim_delivered() found delivered are gone from the
    records; so goes what is stored under their local id, or it would be back,
    unconfirmed for good, when the chat is opened again."""
    if delivered:
        streak_of(window).confirmed()
    for local_id, message_id in delivered.items():
        forget_local_id(window, jid, local_id, message_id)
