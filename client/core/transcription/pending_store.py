"""The automatic transcriptions still owed, kept across a restart.

The queue (auto_queue.AutoTranscriptionQueue) lives in memory, so closing
WinZapp (or an update) lost whatever was waiting. With Settings' "resume on
next start" on, the chat and message ids of the waiting ones are kept in the
account database -- never the message itself, which is read back from there.

Every database call runs on one worker thread of this object: its methods are
called from the UI thread, which never waits for the database. See
docs/reference/pending-transcriptions.md for what it guarantees.
"""

import logging
import queue
import threading
import time

#: The system_metadata key holding [[jid, message id, queued at], ...].
KEY = "pending_auto_transcriptions"
#: Only a guard against a runaway list, far past any real backlog (about 7 MB
#: of ids): everything owed is kept until it is done.
MAX_ENTRIES = 100_000
#: A removal waits this long to be written with the next ones: each write is
#: the whole list. One lost to a crash only offers a message again, and the
#: queue finds it done.
SAVE_SECONDS = 15.0
#: The pause before reading the list again when the database refused.
READ_RETRY_SECONDS = 5.0


class PendingStore:
    def __init__(self, db, clock=time.time, sleep=time.sleep):
        self._db = db
        self._clock = clock
        self._sleep = sleep
        self._entries = None  # read from the database by the first operation
        self._operations = queue.Queue()
        #: Raised by reset(): an operation asked before it is not run after it.
        self._generation = 0
        self._dirty = False
        self._urgent = False  # an addition waits for no other
        self._saved_at = time.monotonic()
        threading.Thread(target=self._work, daemon=True,
                         name="winzapp-pending-transcriptions").start()

    def add_many(self, keys) -> None:
        """Keep these (jid, message id)."""
        keys = list(keys)
        if keys:
            self._ask(lambda: self._add(keys))

    def add(self, jid: str, msg_id: str) -> None:
        self.add_many([(jid, msg_id)])

    def remove_many(self, keys) -> None:
        keys = list(keys)
        if keys:
            self._ask(lambda: self._remove(keys))

    def remove(self, jid: str, msg_id: str) -> None:
        self.remove_many([(jid, msg_id)])

    def clear(self) -> None:
        self._ask(self._clear)

    def reset(self) -> None:
        """The data on disk is about to be another account's: forget all of
        this one's, what was asked and not done yet included. The empty list
        written last also covers a write already under way."""
        self._generation += 1
        self._ask(lambda: self._clear(write=True))

    def load(self, on_loaded) -> None:
        """Call on_loaded([(jid, msg_id), ...]), oldest first, on the worker."""
        self._ask(lambda: on_loaded(list(self._entries)))

    def flush(self, timeout: float) -> bool:
        """Wait up to `timeout` seconds for the operations asked so far."""
        done = threading.Event()

        def _flushed():
            self._save()
            done.set()

        self._ask(_flushed)
        return done.wait(timeout)

    def _ask(self, operation) -> None:
        self._operations.put((self._generation, operation))

    # -- On the worker thread -------------------------------------------------

    def _work(self):
        while True:
            try:
                generation, operation = self._operations.get(
                    timeout=SAVE_SECONDS if self._dirty else None)
            except queue.Empty:
                self._guarded(self._save)
                continue
            # The operation waits for the list, it is not lost with the read.
            while self._entries is None and not self._guarded(self._read):
                self._sleep(READ_RETRY_SECONDS)
            if generation == self._generation:
                self._guarded(operation)
            # One write for a burst of operations, not one for each: the
            # list can hold thousands after a long absence.
            overdue = time.monotonic() - self._saved_at >= SAVE_SECONDS
            if (self._urgent and self._operations.empty()) or overdue:
                self._guarded(self._save)

    @staticmethod
    def _guarded(work) -> bool:
        try:
            work()
            return True
        except Exception as exc:
            logging.warning("[transcription] the pending list failed: %s",
                            type(exc).__name__)
            return False

    def _read(self) -> None:
        stored = self._db.get_metadata_json(KEY, [])
        entries = {}
        for row in stored if isinstance(stored, list) else []:
            try:
                jid, msg_id, at = row
                if jid and msg_id:
                    entries[(str(jid), str(msg_id))] = float(at)
            except (TypeError, ValueError):
                continue
        self._entries = entries

    def _save(self):
        if not self._dirty:
            return
        self._db.set_metadata_json(
            KEY, [[jid, msg_id, at] for (jid, msg_id), at in self._entries.items()])
        self._dirty = self._urgent = False
        self._saved_at = time.monotonic()

    def _add(self, keys):
        now = self._clock()
        for key in keys:
            if key not in self._entries:
                self._entries[key] = now
                self._dirty = self._urgent = True
        while len(self._entries) > MAX_ENTRIES:
            self._entries.pop(next(iter(self._entries)))

    def _remove(self, keys):
        for key in keys:
            if self._entries.pop(key, None) is not None:
                self._dirty = True

    def _clear(self, write=False):
        if self._entries or write:
            self._entries = {}
            self._dirty = self._urgent = True
