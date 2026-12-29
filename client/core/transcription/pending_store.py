"""The automatic transcriptions still owed, kept across a restart.

The queue (auto_queue.AutoTranscriptionQueue) lives in memory, so closing
WinZapp (or an update) lost whatever was waiting. With Settings' "resume on
next start" on, the chat and message ids of the waiting ones are kept in the
account database -- never the message itself, which is read back from there.

Every database call runs on one worker thread of this object: add() and
remove() are called from the UI thread, which never waits for the database.
"""

import logging
import queue
import threading
import time

#: The system_metadata key holding [[jid, message id, queued at], ...].
KEY = "pending_auto_transcriptions"
MAX_ENTRIES = 200
#: An entry older than this is dropped instead of resumed.
MAX_AGE_SECONDS = 7 * 24 * 3600.0


class PendingStore:
    def __init__(self, db, clock=time.time):
        self._db = db
        self._clock = clock
        self._entries = None  # read from the database by the first operation
        self._operations = queue.Queue()
        threading.Thread(target=self._work, daemon=True,
                         name="winzapp-pending-transcriptions").start()

    def add(self, jid: str, msg_id: str) -> None:
        self._operations.put(lambda: self._add(jid, msg_id))

    def remove(self, jid: str, msg_id: str) -> None:
        self._operations.put(lambda: self._remove(jid, msg_id))

    def clear(self) -> None:
        self._operations.put(self._clear)

    def load(self, on_loaded) -> None:
        """Call on_loaded([(jid, msg_id), ...]), oldest first, on the worker."""
        self._operations.put(lambda: on_loaded(list(self._entries)))

    def flush(self, timeout: float) -> bool:
        """Wait up to `timeout` seconds for the operations asked so far."""
        done = threading.Event()
        self._operations.put(done.set)
        return done.wait(timeout)

    # -- On the worker thread -------------------------------------------------

    def _work(self):
        while True:
            operation = self._operations.get()
            try:
                if self._entries is None:
                    self._entries = self._read()
                operation()
            except Exception as exc:
                logging.warning("[transcription] the pending list failed: %s",
                                type(exc).__name__)

    def _read(self) -> dict:
        stored = self._db.get_metadata_json(KEY, [])
        oldest = self._clock() - MAX_AGE_SECONDS
        entries = {}
        for row in stored if isinstance(stored, list) else []:
            try:
                jid, msg_id, at = row
                if jid and msg_id and float(at) >= oldest:
                    entries[(str(jid), str(msg_id))] = float(at)
            except (TypeError, ValueError):
                continue
        return entries

    def _write(self):
        self._db.set_metadata_json(
            KEY, [[jid, msg_id, at] for (jid, msg_id), at in self._entries.items()])

    def _add(self, jid, msg_id):
        if (jid, msg_id) in self._entries:
            return
        self._entries[(jid, msg_id)] = self._clock()
        while len(self._entries) > MAX_ENTRIES:
            self._entries.pop(next(iter(self._entries)))
        self._write()

    def _remove(self, jid, msg_id):
        if self._entries.pop((jid, msg_id), None) is not None:
            self._write()

    def _clear(self):
        if self._entries:
            self._entries = {}
            self._write()
