"""What an account's database remembers of the history it shared with another
copy of the account, for the merge (account_merge.py).

The newest message both copies hold tells up to when they had the same history:
what the other has at or before it, and this one lacks, was deleted here. When
the chat deleted here is the one that held those messages, nothing in the two
databases tells any more. So the ids of the newest shared messages are written
down, and one of them that the other copy still has counts as shared although it
is no longer here. Only messages that were really here are noted, and undoing an
import takes its own out (forget): it was never history the two shared.

It is kept inside the database it describes (``system_metadata``), so it goes
back or away with it: a safety copy put back, a lost database, a logout. The
resync that empties the chats and keeps the metadata deletes it (start_over).

``src`` is the other copy's database, attached to the connection.
"""
import json
import time
import uuid

#: Random, one per database; a copy of the account keeps it, a safety copy does
#: not (forget_id): put back, it is not what others were copied from any more.
ID_KEY = "history_id"
#: [[time, message id], ...]: held here once, and in another copy.
SHARED_KEY = "shared_history"
#: {"of": the other's ID_KEY, "until": time}: when this copy was made from it.
COPIED_KEY = "shared_history_copied"

NEWEST = 50         # noted each time: some may be deleted in the other copy too
MAX_NOTED = 500

GET_ID_SQL = f"SELECT value FROM system_metadata WHERE key='{ID_KEY}'"
PUT_SQL = "INSERT OR REPLACE INTO system_metadata (key, value) VALUES (?, ?)"


def new_id_row():
    """Parameters of PUT_SQL."""
    return ID_KEY, uuid.uuid4().hex


def start_over():
    """[(sql, parameters)] for the transaction that empties the messages."""
    return [("DELETE FROM system_metadata WHERE key IN (?, ?)", (SHARED_KEY, COPIED_KEY)),
            (PUT_SQL, new_id_row())]


def has_table(conn, schema, table):
    return conn.execute(f"SELECT 1 FROM {schema}.sqlite_master WHERE type='table' AND name=?",
                        (table,)).fetchone() is not None


def _get(conn, schema, key):
    if not has_table(conn, schema, "system_metadata"):
        return None
    row = conn.execute(f"SELECT value FROM {schema}.system_metadata WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def _get_json(conn, schema, key):
    try:
        return json.loads(_get(conn, schema, key) or "null")
    except ValueError:
        return None


def _put(conn, key, value):
    if has_table(conn, "main", "system_metadata"):
        conn.execute("INSERT OR REPLACE INTO main.system_metadata (key, value) VALUES (?, ?)", (key, value))


def _noted(conn) -> list:
    found = _get_json(conn, "main", SHARED_KEY)
    return [tuple(row) for row in found
            if isinstance(row, list) and len(row) == 2 and isinstance(row[0], (int, float))
            and isinstance(row[1], str)] if isinstance(found, list) else []


def _note(conn, rows) -> None:
    new = set(rows)
    kept = [row for row in _noted(conn) if row not in new] + rows
    _put(conn, SHARED_KEY, json.dumps(kept[-MAX_NOTED:]))


def _newest(conn, schema, only="") -> list:
    """Never one from the future: a wrong clock there would keep every message
    after it out of the next merges."""
    return [tuple(row) for row in conn.execute(
        f"SELECT s.timestamp, s.message_id FROM {schema}.messages s "
        f"WHERE s.timestamp <= ? {only} ORDER BY s.timestamp DESC, s.message_id LIMIT ?",
        (int(time.time()), NEWEST))]


def note_both_hold(conn) -> None:
    """The newest messages this copy and ``src`` hold now."""
    if has_table(conn, "main", "messages") and has_table(conn, "src", "messages"):
        _note(conn, _newest(conn, "src", "AND EXISTS (SELECT 1 FROM main.messages m "
                                         "WHERE m.message_id = s.message_id)"))


def note_copied(conn) -> None:
    """In a copy just made: it and its source hold the same."""
    if not has_table(conn, "main", "messages"):
        return
    newest = _newest(conn, "main")
    _note(conn, newest)
    _put(conn, COPIED_KEY, json.dumps({"of": _get(conn, "main", ID_KEY),
                                       "until": newest[0][0] if newest else 0}))


def forget(conn, message_ids) -> None:
    """These were never shared after all: the import that brought them was undone."""
    gone, noted = set(message_ids), _noted(conn)
    kept = [row for row in noted if row[1] not in gone]
    if len(kept) != len(noted):
        _put(conn, SHARED_KEY, json.dumps(kept))


def forget_id(conn) -> None:
    """In a safety copy (see ID_KEY). The next start gives it another."""
    if has_table(conn, "main", "system_metadata"):
        conn.execute("DELETE FROM main.system_metadata WHERE key=?", (ID_KEY,))
        conn.commit()


def shared_until(conn, src_made_from_this=False, this_made_from_src=False) -> float:
    """Up to when the notes say both had the same history (0: they do not say).
    The two flags: the folder one copy was made from is the other's."""
    until = 0
    if has_table(conn, "src", "messages"):
        # By id alone: a chat may have changed its address in one of the copies.
        for _when, message_id in sorted(_noted(conn), reverse=True):
            row = conn.execute("SELECT MAX(timestamp) FROM src.messages WHERE message_id=?",
                               (message_id,)).fetchone()
            if row[0]:
                until = row[0]
                break
    if src_made_from_this:
        until = max(until, _copied_until(conn, "src", "main"))
    if this_made_from_src:
        until = max(until, _copied_until(conn, "main", "src"))
    return until


def _copied_until(conn, copy, source) -> float:
    """When *copy* was made, if *source* is still the database it was made from."""
    copied, source_id = _get_json(conn, copy, COPIED_KEY), _get(conn, source, ID_KEY)
    if (isinstance(copied, dict) and source_id and copied.get("of") == source_id
            and isinstance(copied.get("until"), (int, float))):
        return copied["until"]
    return 0
