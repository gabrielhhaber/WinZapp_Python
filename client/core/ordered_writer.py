"""Database writes the UI thread hands off, run in order on one worker.

Every DatabaseBridge call waits for the single SQLite connection, behind
whatever a sync queued before it: measured, a small write went from 3 ms to
a median of 111 ms with six sync workers on an SSD, and seconds on a slow
disk. A message handler on the UI thread that persists a new LID mapping
froze the window for that long. Handed to this writer, the same calls run in
the same order, on a worker, and the UI goes on.

``drain()`` waits for what is queued, so shutdown can flush before the
database closes.
"""

import logging
import queue
import threading


class OrderedWriter:
    """One daemon thread running submitted callables first in, first out."""

    def __init__(self, name):
        self._name = name
        self._queue = queue.Queue()
        self._lock = threading.Lock()
        self._pending = 0
        self._idle = threading.Event()
        self._idle.set()
        self._thread = None

    def submit(self, fn):
        """Queue *fn*; it runs after everything submitted before it."""
        with self._lock:
            self._pending += 1
            self._idle.clear()
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True, name=self._name)
                self._thread.start()
        self._queue.put(fn)

    def drain(self, timeout):
        """Wait up to *timeout* seconds for the queue to empty; True if it did."""
        return self._idle.wait(timeout)

    @property
    def pending(self):
        return self._pending

    def _run(self):
        while True:
            fn = self._queue.get()
            try:
                fn()
            except Exception:
                logging.exception("[%s] queued write failed", self._name)
            finally:
                with self._lock:
                    self._pending -= 1
                    if self._pending <= 0:
                        self._pending = 0
                        self._idle.set()
