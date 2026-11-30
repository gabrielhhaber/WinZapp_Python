"""Merging the messages of another copy of the same account (issue #984).

A portable WinZapp that started on a copy of the installed WinZapp's accounts
(installed_account_copy.py) is the same linked device, but from then on each
copy keeps its own ``messages.db``: what is sent or received while one runs
never reaches the other, and WhatsApp has no way to deliver it again. This
module brings the missing messages across.

Everything runs on files, before the account's database is opened, so no
in-memory state has to be reconciled: ``merge_account_data()`` is called from
``MainWindow.prepare_sync()`` (see ``main_window/account_merge_ui.py``).

* **Only what the other copy has and this one lacks is added** (messages by
  their (message_id, remote_jid) key, chats, contacts, LID mappings, status
  updates, and the encrypted media files by name). A row both copies hold is
  never changed: an edit, a deletion or a status that differs stays as this
  copy has it.
* **The other copy is only read.** Its database is copied to a temporary
  folder first (its ``-wal`` file included) and read from there.
* **Both copies must share the account key** (``secret.key``): the payload
  columns are encrypted, and rows are copied as they are. A different key
  means the folder is another account, and nothing is merged.
* **This copy's database is backed up first** (``messages.db.before-merge``)
  and the merge is one transaction, so a failure leaves it as it was.
"""

import json
import logging
import os
import shutil
import sqlite3
import tempfile

DB_NAME = "messages.db"
KEY_NAME = "secret.key"
PENDING_NAME = "pending_merge.json"
COPIED_FROM_NAME = "copied_from.json"
BACKUP_NAME = "messages.db.before-merge"
#: Encrypted per-message files, named by message id.
MEDIA_DIRS = ("media", "voice_messages")

#: table -> columns that identify a row
_TABLES = {
    "messages": ("message_id", "remote_jid"),
    "chats": ("jid",),
    "contacts": ("jid",),
    "lid_mappings": ("lid_jid",),
    "status_updates": ("participant_jid", "message_id"),
}


class MergeError(Exception):
    """The merge cannot start; ``code`` is a short reason for the log."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _write_json(path, value):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(value, handle)
    os.replace(tmp, path)


def resolve_source_dir(chosen, account_id):
    """The other copy's account folder inside *chosen*, or None.

    *chosen* may be that folder itself, the copy's ``data`` folder, or the
    folder holding ``WinZapp.exe`` (the one a person is likely to pick)."""
    if not chosen or not account_id:
        return None
    for candidate in (
        chosen,
        os.path.join(chosen, "accounts", account_id),
        os.path.join(chosen, "data", "accounts", account_id),
    ):
        if os.path.isfile(os.path.join(candidate, DB_NAME)):
            return candidate
    return None


def _same_dir(a, b):
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except (OSError, ValueError):
        return False


def check_source(source_dir, own_dir):
    """None when *source_dir* is another copy of this account; else why not."""
    if _same_dir(source_dir, own_dir):
        return "same-folder"
    if not os.path.isfile(os.path.join(source_dir, DB_NAME)):
        return "no-database"
    try:
        with open(os.path.join(source_dir, KEY_NAME), "rb") as handle:
            theirs = handle.read()
        with open(os.path.join(own_dir, KEY_NAME), "rb") as handle:
            ours = handle.read()
    except OSError:
        return "no-key"
    return None if theirs and theirs == ours else "other-account"


def _snapshot(source_dir, workdir):
    """A private copy of the other copy's database (-wal and -shm with it)."""
    target = os.path.join(workdir, DB_NAME)
    for suffix in ("", "-wal", "-shm"):
        path = os.path.join(source_dir, DB_NAME + suffix)
        if os.path.isfile(path):
            shutil.copy2(path, target + suffix)
    return target


def _columns(conn, schema, table):
    return [row[1] for row in conn.execute(f'PRAGMA {schema}.table_info("{table}")')]


def _shared_columns(conn, table):
    own = _columns(conn, "main", table)
    other = set(_columns(conn, "src", table))
    return [c for c in own if c in other]


def _has_table(conn, schema, table):
    row = conn.execute(
        f"SELECT 1 FROM {schema}.sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _missing_where(table, keys):
    on = " AND ".join(f's."{k}" = m."{k}"' for k in keys)
    return f'NOT EXISTS (SELECT 1 FROM main."{table}" m WHERE {on})'


def count_missing(source_dir, own_dir):
    """How many messages the other copy has that this one lacks. 0 on any
    problem: it only decides whether to offer the merge."""
    try:
        if check_source(source_dir, own_dir):
            return 0
        with tempfile.TemporaryDirectory(prefix="winzapp-merge-") as workdir:
            snap = _snapshot(source_dir, workdir)
            conn = sqlite3.connect(os.path.join(own_dir, DB_NAME), timeout=5)
            try:
                conn.execute("ATTACH DATABASE ? AS src", (snap,))
                if not _has_table(conn, "src", "messages"):
                    return 0
                return conn.execute(
                    "SELECT COUNT(*) FROM src.messages s WHERE "
                    + _missing_where("messages", _TABLES["messages"])
                ).fetchone()[0]
            finally:
                conn.close()
    except Exception:
        logging.exception("[account-merge] counting the missing messages failed")
        return 0


def _copy_media(source_dir, own_dir):
    copied = 0
    for name in MEDIA_DIRS:
        src, dst = os.path.join(source_dir, name), os.path.join(own_dir, name)
        if not os.path.isdir(src):
            continue
        os.makedirs(dst, exist_ok=True)
        for entry in os.listdir(src):
            target = os.path.join(dst, entry)
            source = os.path.join(src, entry)
            if os.path.exists(target) or not os.path.isfile(source):
                continue
            try:
                shutil.copy2(source, target)
                copied += 1
            except OSError:
                logging.warning("[account-merge] a media file could not be copied")
    return copied


def merge_account_data(source_dir, own_dir):
    """Add what *source_dir* has and *own_dir* lacks; returns the counts as a
    dict (``messages``, ``chats``, ``contacts``, ``files``).

    Raises MergeError before touching anything when the folders do not
    qualify, and re-raises any other failure after restoring nothing needs
    restoring: the rows go in as one transaction."""
    reason = check_source(source_dir, own_dir)
    if reason:
        raise MergeError(reason)
    own_db = os.path.join(own_dir, DB_NAME)
    if not os.path.isfile(own_db):
        raise MergeError("no-own-database")
    counts = {"messages": 0, "chats": 0, "contacts": 0, "files": 0}
    with tempfile.TemporaryDirectory(prefix="winzapp-merge-") as workdir:
        snap = _snapshot(source_dir, workdir)
        shutil.copy2(own_db, os.path.join(own_dir, BACKUP_NAME))
        conn = sqlite3.connect(own_db, timeout=15, isolation_level=None)
        try:
            conn.execute("ATTACH DATABASE ? AS src", (snap,))
            conn.execute("BEGIN IMMEDIATE")
            try:
                for table, keys in _TABLES.items():
                    if not (_has_table(conn, "main", table) and _has_table(conn, "src", table)):
                        continue
                    cols = _shared_columns(conn, table)
                    if not all(k in cols for k in keys):
                        continue
                    names = ", ".join(f'"{c}"' for c in cols)
                    picked = ", ".join(f's."{c}"' for c in cols)
                    cursor = conn.execute(
                        f'INSERT OR IGNORE INTO main."{table}" ({names}) '
                        f'SELECT {picked} FROM src."{table}" s WHERE '
                        + _missing_where(table, keys)
                    )
                    if table in counts:
                        counts[table] = cursor.rowcount
                _refresh_chat_last_message(conn)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()
    counts["files"] = _copy_media(source_dir, own_dir)
    return counts


def _refresh_chat_last_message(conn):
    """A chat both copies hold takes the other copy's last message and time
    when it is newer: the chat list reads them from the chat row."""
    if not (_has_table(conn, "main", "chats") and _has_table(conn, "src", "chats")):
        return
    cols = set(_shared_columns(conn, "chats"))
    if not {"jid", "t", "last_message_json"} <= cols:
        return
    conn.execute(
        'UPDATE main.chats SET '
        'last_message_json = (SELECT s.last_message_json FROM src.chats s WHERE s.jid = main.chats.jid), '
        't = (SELECT s.t FROM src.chats s WHERE s.jid = main.chats.jid) '
        'WHERE EXISTS (SELECT 1 FROM src.chats s WHERE s.jid = main.chats.jid '
        'AND s."t" > main.chats."t")'
    )


# ── the request left for the next start ──────────────────────────────────

def request_merge(own_dir, source_dir):
    """Leave a request for the next start of this account."""
    _write_json(os.path.join(own_dir, PENDING_NAME), {"source": source_dir})


def pending_source(own_dir):
    data = _read_json(os.path.join(own_dir, PENDING_NAME))
    source = data.get("source") if isinstance(data, dict) else None
    return source if isinstance(source, str) and source else None


def clear_pending(own_dir):
    try:
        os.remove(os.path.join(own_dir, PENDING_NAME))
    except OSError:
        pass


def remember_origin(own_dir, source_dir):
    """Written when a portable copy takes the installed copy's account, so the
    merge can be offered later without asking where the other copy is."""
    _write_json(os.path.join(own_dir, COPIED_FROM_NAME), {"source": source_dir, "offered": 0})


def origin(own_dir):
    """(source folder, signature of the last offer) of the copy this account
    came from, or (None, 0)."""
    data = _read_json(os.path.join(own_dir, COPIED_FROM_NAME))
    if not isinstance(data, dict) or not isinstance(data.get("source"), str):
        return None, 0
    offered = data.get("offered")
    return data["source"], offered if isinstance(offered, (int, float)) else 0


def source_signature(source_dir):
    """Changes whenever the other copy's database is written to."""
    total = 0
    for suffix in ("", "-wal"):
        try:
            total += int(os.stat(os.path.join(source_dir, DB_NAME + suffix)).st_mtime)
        except OSError:
            pass
    return total


def mark_offered(own_dir, source_dir):
    _write_json(os.path.join(own_dir, COPIED_FROM_NAME),
                {"source": source_dir, "offered": source_signature(source_dir)})
