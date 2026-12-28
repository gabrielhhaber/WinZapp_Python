"""A durable list of the database changes a server event asked for.

A chat cleared or a message deleted on another device is applied to memory at
once and to the database later, by a writer thread (ordered_db_writes.py).
Between the two the change exists only in memory, so leaving WinZapp (or the
process dying) before the writer got to it would bring the deleted message
back on the next start. This journal closes that gap:

* the change is appended here, on the window's thread, BEFORE it is handed to
  the writer (one short append to a small local file, never the database);
* when the database has the change, a "done" line is appended;
* at start the changes without a "done" line are handed to the writer again.

Every change is a DELETE, which is idempotent: running one twice, or one that
already ran before the "done" line was written, is harmless. That is why no
two-phase protocol is needed.

Records carry FORMAT. Those without it come from alphas that never ran what they
found here at start, so they can be weeks old, with history imported since that
they would erase: they are left out.

Lines are encrypted with the database's key: they hold chat and message ids.
The file holds no message text. A line that does not decrypt is skipped.
"""
import json
import logging
import os
import threading
import time


# Ids deleted per database call: a long list is several short holds of the
# write lock, so a message arriving meanwhile is not kept waiting for all of it.
DELETE_CHUNK = 500

#: Of a record: written by a version that runs what is left at the next start.
FORMAT = 2


def apply_op(db, op) -> None:
    """Run one change against *db* (a DatabaseBridge). Raises on failure."""
    kind = op["k"]
    if kind == "delete_message":
        for alias in op["aliases"]:
            db.delete_message(alias, op["mid"])
    elif kind == "delete_messages":
        ids = list(op["ids"])
        for alias in op["aliases"]:
            for start in range(0, len(ids), DELETE_CHUNK):
                db.delete_messages(alias, ids[start:start + DELETE_CHUNK])
    elif kind == "clear":
        db.delete_chat_messages_through(op["jid"], op["before"], op["ids"], op["keep"])
    elif kind == "edit_events":
        for jid, ids in op["events"]:
            for event_id in ids:
                db.delete_message(jid, event_id)
    elif kind == "delete_chat":
        db.delete_chat_through(op["jid"], op["before"], op.get("ids", ()))
    else:
        raise ValueError("unknown journal change")


_REQUIRED = {
    "delete_message": ("aliases", "mid"),
    "delete_messages": ("aliases", "ids"),
    "clear": ("jid", "before", "ids", "keep"),
    "edit_events": ("events",),
    "delete_chat": ("jid", "before"),
}


def is_valid_op(op) -> bool:
    """Whether *op* has a known kind and every field that kind needs. Only this
    check may drop a change as unusable; a failure while applying a valid one
    is retried."""
    kind = op.get("k") if isinstance(op, dict) else None
    return kind in _REQUIRED and all(field in op for field in _REQUIRED[kind])


def op_delete_message(aliases, mid):
    return {"k": "delete_message", "aliases": list(aliases), "mid": mid}


def op_delete_messages(aliases, ids):
    """Delete the messages *ids* of one chat (a selection, a batch mirrored from
    the phone), in as few database calls as it takes. *aliases* are the chat's
    address forms (remote_message_state.chat_aliases): while the change waits,
    a chat kept under its @lid can be merged into its phone JID, and a delete
    that named only the first form would find nothing and be marked done."""
    return {"k": "delete_messages", "aliases": sorted(aliases), "ids": list(ids)}


def op_clear(jid, before, ids, keep):
    return {"k": "clear", "jid": jid, "before": int(before),
            "ids": list(ids), "keep": list(keep)}


def op_delete_chat(jid, before=None, ids=()):
    """Delete a conversation's messages older than *before* (now by default),
    the ones named in *ids* (what the window had of it) and its row.
    Time-bounded like a clear: a message that arrives while the change waits in
    the queue is newer and must not be erased with the rest."""
    return {"k": "delete_chat", "jid": jid,
            "before": int(time.time() if before is None else before), "ids": list(ids)}


def op_edit_events(events):
    return {"k": "edit_events", "events": [[j, list(i)] for j, i in events]}


def tombstone_for(op):
    """What a read must hide while *op* has not reached the database."""
    from core.ordered_db_writes import Tombstone
    kind = op.get("k")
    if kind == "delete_message":
        return Tombstone(op["aliases"], [op["mid"]])
    if kind == "delete_messages":
        return Tombstone(op["aliases"], op["ids"])
    if kind == "clear":
        return Tombstone([op["jid"]], op["ids"], before=op["before"], keep=op["keep"])
    if kind == "delete_chat":
        return Tombstone([op["jid"]], op.get("ids", ()), before=op["before"])
    if kind == "edit_events":
        return Tombstone([j for j, _ in op["events"]],
                         [i for _, ids in op["events"] for i in ids])
    return None


class Journal:
    def __init__(self, path_fn, fernet_fn, account_fn=lambda: ""):
        """*account_fn* names the account a change belongs to. The file already
        lives in that account's own folder; the name is written into every
        record as well, so a file that ended up in another account's folder
        (a copied or restored data folder) is never applied to it."""
        self._path_fn, self._fernet_fn, self._account_fn = path_fn, fernet_fn, account_fn
        self._lock = threading.Lock()
        self._outstanding = set()
        self._seeded = False
        self._line_checked = False
        self._read_failed = False     # the last read could not read the file
        self._skipped = 0             # lines the last read left out (unreadable, other account)

    @property
    def folder(self) -> str:
        """The account's data folder, where the file is."""
        return os.path.dirname(self._path_fn())

    def _line(self, record):
        return self._fernet_fn().encrypt(json.dumps(record).encode()) + b"\n"

    def _write(self, data, mode="ab"):
        path = self._path_fn()
        if mode == "ab" and not self._line_checked:
            # A crash in the middle of an append leaves a line without its end;
            # the next record must not be glued onto it.
            self._line_checked = True
            try:
                with open(path, "rb") as existing:
                    existing.seek(0, 2)
                    if existing.tell():
                        existing.seek(-1, 2)
                        if existing.read(1) != b"\n":
                            data = b"\n" + data
            except FileNotFoundError:
                pass
        try:
            with open(path, mode) as handle:
                handle.write(data)
        except BaseException:
            # A write that failed half way (no space left) can leave a line
            # without its end: look at the end of the file again before the
            # next append, so the next record is not glued onto it.
            self._line_checked = False
            raise

    def _seed(self):
        """Under the lock: learn what an earlier run left in the file, once,
        before this run can empty it (it must never truncate what it has not
        read)."""
        if not self._seeded:
            found = self._read()
            if self._read_failed:
                return              # unknown contents: try again, and do not empty the file meanwhile
            self._seeded = True
            self._outstanding.update(seq for seq, _ in found)

    def append(self, op):
        """Record *op*; its sequence number, or None if it could not be saved."""
        seq = time.time_ns()
        try:
            with self._lock:
                self._seed()
                self._write(self._line({"s": seq, "op": op, "a": self._account_fn(), "v": FORMAT}))
                self._outstanding.add(seq)
            return seq
        except Exception as exc:
            logging.warning("[server-event-journal] could not record a change: %s",
                            type(exc).__name__)
            return None

    def mark_done(self, seq):
        if seq is None:
            return
        try:
            with self._lock:
                self._seed()
                self._outstanding.discard(seq)
                if not self._outstanding and self._seeded and not self._skipped:
                    # nothing is waiting and everything in it was read: the
                    # file has no value left
                    self._write(b"", "wb")
                else:
                    self._write(self._line({"d": seq}))
        except Exception as exc:
            logging.warning("[server-event-journal] could not mark a change done: %s",
                            type(exc).__name__)

    def pending(self):
        """[(seq, op)] recorded and not done, in the order they were recorded."""
        with self._lock:
            found = self._read()
            if not self._read_failed:
                self._seeded = True
                self._outstanding.update(s for s, _ in found)
        return found

    def settled(self) -> bool:
        """Whether the file, read again now, holds nothing left to do. False too
        when it cannot be read."""
        return not self.pending() and not self._read_failed

    def _read(self):
        self._read_failed, self._skipped = False, 0
        try:
            with open(self._path_fn(), "rb") as handle:
                lines = handle.read().splitlines()
        except FileNotFoundError:
            return []
        except Exception as exc:
            self._read_failed = True
            logging.warning("[server-event-journal] could not read: %s", type(exc).__name__)
            return []
        ops, done = {}, set()
        fernet = self._fernet_fn()
        for line in lines:
            try:
                record = json.loads(fernet.decrypt(line))
            except Exception:
                self._skipped += 1
                continue
            if "d" in record:
                done.add(record["d"])
            elif "op" in record and isinstance(record.get("s"), int):
                if record.get("v") != FORMAT:
                    continue            # see the module's docstring
                if record.get("a", "") != self._account_fn():
                    self._skipped += 1
                    continue            # another account's change: never applied here
                ops[record["s"]] = record["op"]
        return [(s, ops[s]) for s in sorted(ops) if s not in done]
