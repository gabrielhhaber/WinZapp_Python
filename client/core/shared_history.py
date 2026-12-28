"""What an account's database remembers of the history it shared with another
copy of the account, for the merge (account_merge.py).

The newest message both copies hold tells up to when they had the same history:
what the other has at or before it, and this one lacks, was deleted here. When
the chat deleted here is the one that held those messages, nothing in the two
databases tells any more. So the newest shared messages are written down (id,
chat and time), and one of them that the other copy still has counts as shared
although it is no longer here.

It is kept inside the database it describes (``system_metadata``), so it goes
back or away with it: a safety copy put back, a lost database, a logout. The
resync that empties the chats and keeps the metadata deletes it (``KEYS``).

``src`` is the other copy's database, attached to the connection.
"""
import json
import time
import uuid

#: Random, given to each database when it is first opened; a copy keeps it.
ID_KEY = "history_id"
#: [[time, message id, chat], ...]: held here once, and in another copy.
SHARED_KEY = "shared_history"
#: {"of": the other's ID_KEY, "until": time}: when this copy was made from it.
COPIED_KEY = "shared_history_copied"
KEYS = (ID_KEY, SHARED_KEY, COPIED_KEY)

NEWEST = 50         # noted each time: some may be deleted in the other copy too
MAX_NOTED = 500

ENSURE_ID_SQL = "INSERT OR IGNORE INTO system_metadata (key, value) VALUES (?, ?)"


def new_id_row():
    """Parameters of ENSURE_ID_SQL."""
    return ID_KEY, uuid.uuid4().hex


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
            if isinstance(row, list) and len(row) == 3 and isinstance(row[0], (int, float))
            and isinstance(row[1], str) and isinstance(row[2], str)] if isinstance(found, list) else []


def _note(conn, rows) -> None:
    kept = [row for row in _noted(conn) if row not in set(rows)] + rows
    _put(conn, SHARED_KEY, json.dumps(kept[-MAX_NOTED:]))


def _newest(conn, schema, only="") -> list:
    """Never one from the future: a wrong clock there would keep every message
    after it out of the next merges."""
    return [tuple(row) for row in conn.execute(
        f"SELECT s.timestamp, s.message_id, s.remote_jid FROM {schema}.messages s "
        f"WHERE s.timestamp <= ? {only} ORDER BY s.timestamp DESC, s.message_id LIMIT ?",
        (int(time.time()), NEWEST))]


def note_both_hold(conn) -> None:
    """The newest messages this copy and ``src`` hold now."""
    if has_table(conn, "main", "messages") and has_table(conn, "src", "messages"):
        _note(conn, _newest(conn, "src", "AND EXISTS (SELECT 1 FROM main.messages m WHERE "
                                         "m.message_id = s.message_id AND m.remote_jid = s.remote_jid)"))


def note_merged(conn) -> None:
    """After a merge everything ``src`` has is here, or was deleted here."""
    if has_table(conn, "src", "messages"):
        _note(conn, _newest(conn, "src"))


def note_copied(conn) -> None:
    """In a copy just made: it and its source hold the same."""
    if not has_table(conn, "main", "messages"):
        return
    newest = _newest(conn, "main")
    _note(conn, newest)
    _put(conn, COPIED_KEY, json.dumps({"of": _get(conn, "main", ID_KEY),
                                       "until": newest[0][0] if newest else 0}))


def shared_until(conn, src_made_from_this: bool) -> float:
    """Up to when the notes say both had the same history (0: they do not say).
    *src_made_from_this*: the other copy was made from this folder."""
    until = 0
    if has_table(conn, "src", "messages"):
        for _when, message_id, chat in sorted(_noted(conn), reverse=True):
            row = conn.execute("SELECT timestamp FROM src.messages WHERE message_id=? AND remote_jid=?",
                               (message_id, chat)).fetchone()
            if row:
                until = row[0] or 0
                break
    if src_made_from_this:
        copied, own_id = _get_json(conn, "src", COPIED_KEY), _get(conn, "main", ID_KEY)
        if (isinstance(copied, dict) and own_id and copied.get("of") == own_id
                and isinstance(copied.get("until"), (int, float))):
            until = max(until, copied["until"])
    return until
