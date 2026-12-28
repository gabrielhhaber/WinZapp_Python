"""Deletes an earlier run did not finish, and history added to the database
since (an import from a backup, another copy of the account merged in).

A cleared or deleted chat is written as "everything before this moment". When
such a change is still in the journal (server_event_journal.py) and old history
of that chat is added meanwhile, running it as recorded would erase what the
person has just brought back. History is only added when WinZapp starts, with the
database closed, so:

* `finish_before_adding_history()` runs what is left first, in its place;
* a change older than the last addition (an earlier version never ran them, or
  the step above failed) deletes by name only (`only_named()`). Nothing added is
  lost by that: an addition skips the messages that are there, so a named one
  that is still there is the old one.

Never logged: ids, chats, paths.
"""
import json
import logging
import math
import os

from core.server_event_journal import apply_op, is_valid_op


def only_named(op) -> dict:
    """*op* without its time limit: the messages it names, and no other."""
    return {**op, "before": 0} if "before" in op else op


def history_added_at(folder) -> int:
    """When history was last added to the account of *folder*, in the journal's
    clock (nanoseconds); 0 when it never was."""
    from core.account_merge import BACKUP_PREFIX
    from core.local_history_import import LAST_IMPORT_FILE
    seconds = 0.0
    summary = os.path.join(folder, LAST_IMPORT_FILE)
    try:
        with open(summary, encoding="utf-8") as stream:
            seconds = float(json.load(stream)["timestamp"])
    except FileNotFoundError:
        pass
    except Exception:
        seconds = os.path.getmtime(summary)
    for name in os.listdir(folder):
        # The merge leaves no other date than its safety copy's.
        if name.startswith(BACKUP_PREFIX) and name[len(BACKUP_PREFIX):].isdigit():
            seconds = max(seconds, float(name[len(BACKUP_PREFIX):]))
    # Both dates are whole seconds, cut short: the end of that second. No delete
    # is made in it, the window is not open yet.
    return int((seconds + 1) * 1_000_000_000) if seconds else 0


def leftovers(journal) -> list:
    """The [(seq, op)] an earlier run left in *journal*, safe to run now."""
    found = journal.pending()
    if not found:
        return found
    try:
        added_at = history_added_at(journal.folder)
    except Exception as exc:        # unknown: as if it had just been added
        logging.warning("[leftover-deletes] no date of the last import: %s", type(exc).__name__)
        added_at = math.inf
    return [(seq, only_named(op) if seq <= added_at else op) for seq, op in found]


def finish_before_adding_history(key, journal) -> None:
    """With the database still closed, right before history is added to it. A
    change that fails stays in the journal. Never raises."""
    try:
        found, path = leftovers(journal), os.path.join(journal.folder, "messages.db")
        if not found or not os.path.isfile(path):
            return
        from core.database_bridge import DatabaseBridge
        db = DatabaseBridge(path, key)
        try:
            for seq, op in found:
                try:
                    if is_valid_op(op):
                        apply_op(db, op)
                    journal.mark_done(seq)
                except Exception as exc:
                    logging.warning("[leftover-deletes] one was not done: %s", type(exc).__name__)
        finally:
            db.close()
    except Exception as exc:
        logging.warning("[leftover-deletes] not done before adding history: %s", type(exc).__name__)
