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
  their (message_id, remote_jid) key, chats, contacts, LID mappings,
  and the encrypted media files by name). A row both copies hold is
  never changed: an edit, a deletion or a status that differs stays as this
  copy has it.
* **The other copy is only read.** Its database is copied to a temporary
  folder first (its ``-wal`` file included) and read from there.
* **Both copies must share the account key** (``secret.key``): the payload
  columns are encrypted, and rows are copied as they are. A different key
  means the folder is another account, and nothing is merged.
* **Only what is newer than the history both copies share is brought across.**
  Messages and chats the user deleted here are still in the other copy; the
  newest message both hold marks where the copies diverged, and anything at
  or before it that this copy lacks is taken as deleted on purpose. That mark
  is written down when the copy is made and at each merge (``SHARED_NAME``):
  once the messages it stood on are deleted here, only the note still tells.
* **Deletes this copy had not finished writing are finished first**
  (``before_adding``, core/leftover_deletes.py), after the mark was looked up.
* **This copy's database is backed up first** (a ``messages.db.before-merge-*``
  file made with SQLite's backup API, WAL included) and the merge is one
  transaction, so a failure leaves it as it was.
"""

import json
import logging
import os
import shutil
import sqlite3
import tempfile
import time

from core.account_folders import read_json, same_dir

DB_NAME = "messages.db"
KEY_NAME = "secret.key"
PENDING_NAME = "pending_merge.json"
COPIED_FROM_NAME = "copied_from.json"
#: {folder of the other copy: timestamp of the newest message shared with it},
#: and under COPIED the same for the moment this copy was made, which holds in
#: both directions. A merge's does not: only this side got the other's messages.
SHARED_NAME = "shared_history.json"
COPIED = "copied"
MAX_SHARED = 20
BACKUP_PREFIX = "messages.db.before-merge-"
#: Encrypted per-message files, named by message id.
MEDIA_DIRS = ("media", "voice_messages")

#: table -> columns that identify a row
_TABLES = {
    "messages": ("message_id", "remote_jid"),
    "chats": ("jid",),
    "contacts": ("jid",),
    "lid_mappings": ("lid_jid",),
}


class MergeError(Exception):
    """The merge cannot start; ``code`` is a short reason for the log."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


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


def check_source(source_dir, own_dir):
    """None when *source_dir* is another copy of this account; else why not."""
    if same_dir(source_dir, own_dir):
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


def _newest_message(conn, schema):
    """Its timestamp, never one from the future: a wrong clock there would keep
    every message after it out of the next merge."""
    if not _has_table(conn, schema, "messages"):
        return 0
    newest = conn.execute(f"SELECT MAX(timestamp) FROM {schema}.messages").fetchone()[0] or 0
    return min(int(newest), int(time.time()))


def _shared_points(own_dir) -> dict:
    data = read_json(os.path.join(own_dir, SHARED_NAME))
    return {source: point for source, point in data.items()
            if isinstance(point, int)} if isinstance(data, dict) else {}


def _remember_shared(own_dir, source_dir, point):
    """Never raises: without the note the newest shared message still tells."""
    try:
        points = {source: known for source, known in _shared_points(own_dir).items()
                  if not same_dir(source, source_dir)}
        points[source_dir] = point
        _write_json(os.path.join(own_dir, SHARED_NAME),
                    dict(list(points.items())[-MAX_SHARED:]))
    except Exception as exc:
        logging.warning("[account-merge] the shared history was not noted: %s", type(exc).__name__)


def _shared_until(conn, own_dir, source_dir):
    """Up to when the two copies have the same history."""
    noted = [point for source, point in _shared_points(own_dir).items()
             if same_dir(source, source_dir)]
    made_from = origin(source_dir)[0]
    if made_from and same_dir(made_from, own_dir):
        noted.append(_shared_points(source_dir).get(COPIED, 0))
    return max([_divergence_point(conn), *noted])


def _divergence_point(conn):
    """Timestamp of the newest message both copies hold (0 when none)."""
    if not (_has_table(conn, "main", "messages") and _has_table(conn, "src", "messages")):
        return 0
    row = conn.execute(
        "SELECT MAX(s.timestamp) FROM src.messages s WHERE NOT "
        + _missing_where("messages", _TABLES["messages"])
    ).fetchone()
    return row[0] or 0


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
                    "SELECT COUNT(*) FROM src.messages s WHERE s.timestamp > ? AND "
                    + _missing_where("messages", _TABLES["messages"]),
                    (_shared_until(conn, own_dir, source_dir),),
                ).fetchone()[0]
            finally:
                conn.close()
    except Exception:
        logging.exception("[account-merge] counting the missing messages failed")
        return 0


def _backup_database(db_path, target):
    """A consistent copy of a database in WAL mode (its -wal included)."""
    source = sqlite3.connect(db_path, timeout=15)
    try:
        copy = sqlite3.connect(target)
        try:
            source.backup(copy)
        finally:
            copy.close()
    finally:
        source.close()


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
            if (os.path.exists(target) or entry.endswith(".tmp")
                    or not os.path.isfile(source)):
                continue
            try:
                shutil.copy2(source, target + ".tmp")
                os.replace(target + ".tmp", target)
                copied += 1
            except OSError:
                logging.warning("[account-merge] a media file could not be copied")
    return copied


def merge_account_data(source_dir, own_dir, before_adding=lambda: True):
    """Add what *source_dir* has and *own_dir* lacks; returns the counts as a
    dict (``messages``, ``chats``, ``files``). *before_adding* finishes the
    deletes this copy still owes; False from it stops the merge.

    Raises MergeError before touching anything when the folders do not
    qualify. Any other failure leaves the database as it was: the rows go in
    as one transaction."""
    reason = check_source(source_dir, own_dir)
    if reason:
        raise MergeError(reason)
    own_db = os.path.join(own_dir, DB_NAME)
    if not os.path.isfile(own_db):
        raise MergeError("no-own-database")
    counts = {"messages": 0, "chats": 0, "files": 0}
    with tempfile.TemporaryDirectory(prefix="winzapp-merge-") as workdir:
        snap = _snapshot(source_dir, workdir)
        conn = sqlite3.connect(own_db, timeout=15)
        try:
            conn.execute("ATTACH DATABASE ? AS src", (snap,))
            point, newest = _shared_until(conn, own_dir, source_dir), _newest_message(conn, "src")
        finally:
            conn.close()
        if not before_adding():
            raise RuntimeError("this copy has deletes it could not finish")
        _backup_database(own_db, os.path.join(own_dir, BACKUP_PREFIX + str(int(time.time()))))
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
                    extra, params = "", ()
                    if table == "messages":
                        extra, params = " AND s.timestamp > ?", (point,)
                    elif table == "chats":
                        extra = (' AND (s."t" > ? OR EXISTS (SELECT 1 FROM main.messages m '
                                 'WHERE m.remote_jid = s.jid))')
                        params = (point,)
                    cursor = conn.execute(
                        f'INSERT OR IGNORE INTO main."{table}" ({names}) '
                        f'SELECT {picked} FROM src."{table}" s WHERE '
                        + _missing_where(table, keys) + extra, params)
                    if table in counts:
                        counts[table] = cursor.rowcount
                _refresh_chat_last_message(conn)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()
    _remember_shared(own_dir, source_dir, newest)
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
    data = read_json(os.path.join(own_dir, PENDING_NAME))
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
    own_db = os.path.join(own_dir, DB_NAME)
    if os.path.isfile(own_db):
        conn = sqlite3.connect(own_db, timeout=15)
        try:
            newest = _newest_message(conn, "main")
        finally:
            conn.close()
        _remember_shared(own_dir, COPIED, newest)
        _remember_shared(own_dir, source_dir, newest)


def origin(own_dir):
    """(source folder, signature of the last offer) of the copy this account
    came from, or (None, 0)."""
    data = read_json(os.path.join(own_dir, COPIED_FROM_NAME))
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


# ── is the other copy open, and what to do at startup ────────────────────

def copy_root(source_dir):
    """The folder of the WinZapp that owns *source_dir*
    (``<root>/data/accounts/<id>``), or None for any other layout."""
    accounts = os.path.dirname(os.path.normpath(source_dir))
    data = os.path.dirname(accounts)
    if os.path.basename(accounts) == "accounts" and os.path.basename(data) == "data":
        return os.path.dirname(data)
    return None


def other_copy_running(source_dir, is_alive=None):
    """Whether the other copy may be open. Anything that cannot be verified
    counts as open: its database must not be read while it is written."""
    root = copy_root(source_dir)
    if not root:
        return True
    try:
        import installed_account_copy as installed
        if is_alive is None:
            from update_coord import lease_alive as is_alive
        return installed.installed_running(root, is_alive)
    except Exception:
        logging.exception("[account-merge] could not tell whether the other copy is open")
        return True


def origin_copy_running(own_dir, is_running=other_copy_running):
    """The folder of the copy this account came from when that copy may be
    open, else None (issue #1023).

    A copied account is the same linked device as its origin, so both open at
    once means WhatsApp replaces one connection and the messages that arrive
    in that window reach only one copy's database. The start refuses while
    this returns a folder."""
    source, _ = origin(own_dir)
    if source and is_running(source):
        return source
    return None


def startup_plan(own_dir, is_running=other_copy_running):
    """What the start of this account should do about another copy.

    ``("merge", source)`` a merge the user asked for is due;
    ``("blocked", source)`` it is due but the other copy is open (the request
    is kept); ``("offer", source, count)`` the copy this account came from has
    messages it lacks; None otherwise. The offer is made once per change of
    the other copy's database."""
    source = pending_source(own_dir)
    if source:
        return ("blocked", source) if is_running(source) else ("merge", source)
    source, offered = origin(own_dir)
    if not source or source_signature(source) == offered or is_running(source):
        return None
    missing = count_missing(source, own_dir)
    mark_offered(own_dir, source)
    return ("offer", source, missing) if missing else None
