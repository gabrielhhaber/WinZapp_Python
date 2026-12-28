"""Message deletes, off the window's thread, durable: the ones a server event
asks for, the ones the person makes, and expired temporary messages.

A server event (a chat cleared on the phone, a message deleted there) used to
write to the database from the handler running on the GUI thread. The bridge
makes that thread wait for the database loop, so a busy loop (a sync, a
backfill) froze the window, and the screen reader with it.

Now the memory changes at once and the change goes to one writer thread, in
the order it arrived. What makes that safe:

* DURABLE. Before it is queued a change is appended to a small encrypted
  journal (server_event_journal.py) and marked done once the database has it.
  What was still queued when WinZapp closed, or what failed, is queued again
  at the next start. Nothing is dropped, however long the database takes.
* BOUNDED EXIT. close() stops the writer taking new work, lets what is
  running finish for a limited time, and returns. It never waits longer: what
  is left stays in the journal. After close() a change is only journaled; it
  never touches the closed database and never runs on the caller.
* NEVER WAITS ON THE GUI THREAD. A read of stored messages (opening a
  conversation, older messages, search, starred, calls: the helpers are in
  pending_delete_reads.py) takes snapshot() BEFORE it reads and passes
  the result through hide_pending(): a row an unfinished change is about to
  remove is dropped from what was read. A change that failed keeps hiding its
  rows for the rest of the session, so the person never sees a deleted message
  come back; it is retried with the next change and again at next start.
* ORDER. One thread, first in first out. A failed change is retried at the
  start of the next one's turn, but if it fails again the newer one still
  runs. That is safe only because every change is an idempotent DELETE, so
  the order does not change the outcome; a change that is not one must not
  be added without revisiting this.
* The journal is read on first use, before this run can empty it, and a
  record cut short by a crash is not glued to the next one.
* Failures are logged by exception type only, never an id or a message.
"""
import logging
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from cryptography.fernet import Fernet

from app_paths import data_path
from core.leftover_deletes import finish_before_adding_history
from core.message_time import in_seconds
from core.server_event_journal import Journal, apply_op, is_valid_op, tombstone_for

MAX_ATTEMPTS = 5
#: How many of the last changes deleted_since() can still name.
REMEMBERED = 256


class Tombstone:
    """What an unfinished change is about to remove."""

    def __init__(self, jids, ids=(), before=None, keep=()):
        self.jids = frozenset(j for j in jids if j)
        self.ids = frozenset(i for i in ids if i)
        self.before = before          # rows with a timestamp below this go
        self.keep = frozenset(k for k in keep if k)

    def hides(self, jid, message) -> bool:
        if jid not in self.jids or not isinstance(message, dict):
            return False
        mid = (message.get("key") or {}).get("id")
        if mid in self.keep:
            return False
        if mid in self.ids:
            return True
        if self.before is None:
            return False
        try:
            ts = int(message.get("messageTimestamp", 0) or 0)
        except (TypeError, ValueError):
            return False
        return in_seconds(ts) < self.before


class _Entry:
    def __init__(self, seq, op):
        self.seq, self.op, self.attempts = seq, op, 0
        self.tombstone = tombstone_for(op)


class OrderedDbWrites:
    def __init__(self, get_db=None, journal=None, name: str = "server-event-db"):
        self._get_db = get_db or (lambda: None)
        self._journal = journal
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name)
        self._idle = threading.Condition()
        self._pending = 0
        self._closed = False
        self._entries = []          # every unfinished change: tombstones live here
        self._retry = []            # failed ones, retried before the next change
        self._count = 0
        self._latest = deque(maxlen=REMEMBERED)     # (number, tombstone), finished or not
        self.failures = 0

    # -- handing work over ---------------------------------------------------

    def submit_op(self, op) -> None:
        """Record *op* durably and queue it behind the earlier ones."""
        seq = self._journal.append(op) if self._journal is not None else None
        self._queue(_Entry(seq, op))

    def adopt_journal(self) -> int:
        """At start: queue what an earlier run left unfinished."""
        if self._journal is None:
            return 0
        found = self._journal.pending()
        for seq, op in found:
            self._queue(_Entry(seq, op))
        return len(found)

    def _queue(self, entry) -> None:
        with self._idle:
            self._entries.append(entry)
            self._count += 1
            if entry.tombstone is not None:
                self._latest.append((self._count, entry.tombstone))
            if self._closed:
                return              # stays in the journal for the next start
            self._pending += 1
        try:
            self._executor.submit(self._run, entry)
        except RuntimeError:
            with self._idle:
                self._pending -= 1
                self._idle.notify_all()

    # -- the writer thread ---------------------------------------------------

    def _run(self, entry) -> None:
        try:
            with self._idle:
                retry, self._retry = self._retry, []
            for old in retry:
                self._attempt(old)
            self._attempt(entry)
        finally:
            with self._idle:
                self._pending -= 1
                self._idle.notify_all()

    def _attempt(self, entry) -> None:
        if self._closed_for_writes():
            return                  # not run against a closing database
        if not is_valid_op(entry.op):
            # A change that can never run (unknown kind, missing field): drop it
            # for good instead of replaying it at every start. Only this check
            # drops; whatever fails while applying a valid change is retried.
            logging.warning("[server-event-db] dropping an unusable change")
            self._finish(entry)
            return
        try:
            db = self._get_db()
            if db is None:
                raise RuntimeError("no database")
            apply_op(db, entry.op)
        except Exception as exc:
            entry.attempts += 1
            self.failures += 1
            logging.warning("[server-event-db] %s failed (attempt %d): %s",
                            entry.op.get("k", "?"), entry.attempts, type(exc).__name__)
            if entry.attempts < MAX_ATTEMPTS:
                with self._idle:
                    self._retry.append(entry)
            return
        self._finish(entry)

    def _finish(self, entry) -> None:
        with self._idle:
            if entry in self._entries:
                self._entries.remove(entry)
        if self._journal is not None:
            self._journal.mark_done(entry.seq)

    def _closed_for_writes(self) -> bool:
        with self._idle:
            return self._closed and self._stop_now

    _stop_now = False

    # -- reads ----------------------------------------------------------------

    def snapshot(self) -> tuple:
        """What unfinished changes are about to remove. Take it BEFORE reading."""
        with self._idle:
            return tuple(e.tombstone for e in self._entries if e.tombstone is not None)

    def so_far(self) -> int:
        """How many changes were handed over until now, for removed_since()."""
        with self._idle:
            return self._count

    def removed_since(self, number, jid, message) -> bool:
        """Whether a change handed over after so_far() answered *number*,
        finished or not, removes *message*."""
        with self._idle:
            later = [t for n, t in self._latest if n > number]
        return any(t.hides(jid, message) for t in later)

    @staticmethod
    def hide_pending(snapshot, jid, messages):
        if not snapshot:
            return messages
        return [m for m in messages if not any(t.hides(jid, m) for t in snapshot)]

    # -- state and shutdown ---------------------------------------------------

    def has_pending(self) -> bool:
        with self._idle:
            return self._pending > 0

    def unfinished(self) -> int:
        with self._idle:
            return len(self._entries)

    def wait_for_pending(self, timeout: float) -> bool:
        with self._idle:
            return self._idle.wait_for(lambda: self._pending == 0, timeout)

    def close(self, timeout: float) -> bool:
        """Stop taking work to run, let the running change finish, wait up to
        *timeout* for the queue. True if it emptied. What is left is in the
        journal and is queued again at the next start."""
        with self._idle:
            self._closed = True
        done = self.wait_for_pending(timeout)
        with self._idle:
            self._stop_now = True       # anything still queued is left to the journal
            left = len(self._entries)
        if left:
            logging.warning("[server-event-db] %d change(s) left for the next start", left)
        return done


def _journal_of(mw):
    return Journal(lambda: data_path("server_event_journal.bin"),
                   lambda: Fernet(mw.key),
                   lambda: str(getattr(mw, "account_id", "") or ""))


def finish_leftovers_before_adding_history(mw) -> bool:
    """For what adds history to the closed database at start (an import, a
    merge), which must not go on when this is False: core/leftover_deletes.py."""
    return finish_before_adding_history(mw.key, _journal_of(mw))


def start_server_event_writes(mw) -> None:
    """Give the window its writer, one thread in order, drained before the
    database closes, and queue what an earlier run left in the journal: until
    it is written, reads hide those rows.

    Called once the database is open and before anything is read from it. The
    writer is made here, not beside the window's other queues: those come after
    the first read, so the journal was asked of a writer that did not exist yet
    and never replayed."""
    if getattr(mw, "_server_event_writes", None) is not None:
        return
    mw._server_event_writes = OrderedDbWrites(
        get_db=lambda: getattr(mw, "db", None), journal=_journal_of(mw))
    try:
        mw._server_event_writes.adopt_journal()
    except Exception as exc:
        logging.warning("[server-event-db] the journal was not read: %s", type(exc).__name__)


def submit_db_write(mw, op) -> None:
    """Hand a change to the window's writer; without one, apply it now."""
    writer = getattr(mw, "_server_event_writes", None)
    if writer is None:
        db = getattr(mw, "db", None)
        try:
            apply_op(db, op)
        except Exception as exc:
            logging.warning("[server-event-db] %s failed: %s", op.get("k", "?"), type(exc).__name__)
        return
    writer.submit_op(op)


def pending_snapshot(mw) -> tuple:
    writer = getattr(mw, "_server_event_writes", None)
    return writer.snapshot() if writer is not None else ()


def deletes_so_far(mw) -> int:
    writer = getattr(mw, "_server_event_writes", None)
    return writer.so_far() if isinstance(writer, OrderedDbWrites) else 0


def deleted_since(mw, number, jid, message) -> bool:
    """For a row written on another thread (message_insert.py)."""
    writer = getattr(mw, "_server_event_writes", None)
    return isinstance(writer, OrderedDbWrites) and writer.removed_since(number, jid, message)


def hide_pending_deletes(snapshot, jid, messages):
    return OrderedDbWrites.hide_pending(snapshot, jid, messages)


def save_metadata(mw, key, value) -> None:
    """Persist a metadata value a user action changed, without waiting for the
    database on the window's thread. The newest value wins (the bridge keeps
    the latest per key, retries a failure and drains it at close); a stand-in
    database without that queue is written directly."""
    db = getattr(mw, "db", None)
    if db is None:
        return
    write = getattr(db, "queue_metadata", None) or db.set_metadata_json
    write(key, value)
