"""Deletes an earlier run left in the journal, before old history is added.

A cleared or deleted chat is written as "everything before this moment". When
such a change is still in the journal (server_event_journal.py) and an import or
a merge brings back old history of that chat, running it afterwards would erase
what the person has just recovered. Both add only when WinZapp starts, with the
database closed, so one rule is enough, with no date to compare: nothing is
added until the journal is seen to be empty. Whatever is in it later was asked
for after the history was there.

Never logged: ids, chats, paths.
"""
import logging
import os

from core.server_event_journal import apply_op, is_valid_op


def finish_before_adding_history(key, journal) -> bool:
    """Run what *journal* holds, with the account's database still closed.
    False when something is left, or the journal cannot be read or written: the
    caller must not add anything then. Never raises."""
    try:
        found, path = journal.pending(), os.path.join(journal.folder, "messages.db")
        if found and os.path.isfile(path):
            from core.database_bridge import DatabaseBridge
            db = DatabaseBridge(path, key)
            try:
                for seq, op in found:
                    _finish(db, journal, seq, op)
            finally:
                db.close()
        else:
            for seq, _op in found:      # no database, so nothing to delete
                journal.mark_done(seq)
        done = journal.settled()        # read again: a mark may not have been written
    except Exception as exc:
        logging.warning("[leftover-deletes] not finished: %s", type(exc).__name__)
        return False
    if not done:
        logging.warning("[leftover-deletes] some are left: no history is added")
    return done


def _finish(db, journal, seq, op) -> None:
    try:
        if is_valid_op(op):
            apply_op(db, op)
        journal.mark_done(seq)
    except Exception as exc:
        logging.warning("[leftover-deletes] one was not done: %s", type(exc).__name__)
