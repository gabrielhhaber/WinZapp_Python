"""Writes to the install-wide files that the window does not wait for.

global/app.json and the AI key vaults are shared by every account behind a
cross-process lock whose wait is 10 s. A change made on the wx thread is held
here, written by one thread per file and folded into every read of this process
until it is on disk. Off the wx thread nothing is held: callers write at once
and get their errors, as before.

See docs/reference/settings-persistence.md.
"""

import atexit
import logging
import sys
import threading
import time

#: Longest the flush at exit waits, for all the files together.
EXIT_FLUSH_SECONDS = 10.0
#: Waits between attempts at a file that could not be written.
RETRY_DELAYS = (1.0, 5.0, 15.0, 30.0)

#: Called once for every held change whose write failed. Set by MainWindow.
failure_listener = None

_queues: dict = {}
_queues_lock = threading.Lock()


class Pending:
    """One change still to be written, held here or only journalled."""

    def __init__(self, change, at, journal=None, item=None):
        self.change, self.at, self.journal, self.item = change, at, journal, item


def pending(queue: "WriteQueue", journalled) -> list:
    """The changes a file is still owed, in the order they were made: the held
    ones, and *journalled* [(path, at, change)] that this process does not hold
    (left by another account or an earlier run)."""
    held = [Pending(i.change, i.at, i.journal, i) for i in queue.items()]
    known = {p.journal for p in held}
    held += [Pending(change, at, path) for path, at, change in journalled if path not in known]
    return sorted(held, key=lambda p: p.at)


def on_wx_thread() -> bool:
    """True where waiting would freeze the window: the wx thread of a running
    main loop. Before it starts and after it ends there is no window to freeze,
    and the caller may rely on the file being written when it returns."""
    wx = sys.modules.get("wx")
    app = wx.GetApp() if wx else None
    return app is not None and app.IsMainLoopRunning() and wx.IsMainThread()


def queue_for(path: str) -> "WriteQueue":
    with _queues_lock:
        queue = _queues.get(path)
        if queue is None:
            queue = _queues[path] = WriteQueue()
        return queue


class _Item:
    def __init__(self, change, on_done, at=None, journal=None):
        self.change = change
        self.on_done = on_done
        #: When the person made the change (core/shared_changes.py).
        self.at = time.time() if at is None else at
        #: The file that keeps this removal if the process ends first.
        self.journal = journal
        self.reported = False


class WriteQueue:
    """The changes to one file that are not on disk yet, oldest first.

    The owner writes them: under the file's own cross-process lock it takes
    items(), applies their changes, writes, and calls done(). Any write of the
    file does this, so a later synchronous write can never be overtaken by an
    older held one.
    """

    def __init__(self):
        self._guard = threading.Lock()
        self._items: list = []
        self._worker = None
        self._commit = None
        self._wake = threading.Event()

    def items(self) -> list:
        with self._guard:
            return list(self._items)

    def changes(self) -> list:
        return [item.change for item in self.items()]

    def done(self, items) -> list:
        """Forget *items*, now on disk. Returns their callbacks, for run() once
        the file lock is released."""
        with self._guard:
            self._items = [item for item in self._items if item not in items]
        return [item.on_done for item in items if item.on_done is not None]

    def add(self, change, commit, on_done=None, at=None, journal=None):
        """Hold *change* and have *commit(timeout)* write it in the
        background."""
        with self._guard:
            self._items.append(_Item(change, on_done, at, journal))
            self._commit = commit
            if self._worker is None:
                self._worker = threading.Thread(
                    target=self._run, daemon=True, name="winzapp-shared-files")
                self._worker.start()
        self._wake.set()

    def flush(self, timeout: float):
        """Write what is held, on this thread, waiting at most *timeout* for
        the file's lock. Raises what the write raises."""
        with self._guard:
            commit = self._commit if self._items else None
        if commit is not None:
            commit(timeout)

    def _run(self):
        failures = 0
        while True:
            with self._guard:
                if not self._items:
                    self._worker = None
                    return
                commit = self._commit
            self._wake.clear()
            try:
                commit(10.0)
                failures = 0
            except Exception as exc:
                # Type and errno only: the message can hold the Windows user name.
                logging.warning("[settings] a shared file could not be written: %s errno=%s",
                                type(exc).__name__, getattr(exc, "errno", None))
                self._report()
                self._wake.wait(RETRY_DELAYS[min(failures, len(RETRY_DELAYS) - 1)])
                failures += 1

    def _report(self):
        fresh = [item for item in self.items() if not item.reported]
        for item in fresh:
            item.reported = True
        if fresh and failure_listener is not None:
            try:
                failure_listener()
            except Exception:
                logging.exception("[settings] reporting a failed write failed")


def run(callbacks):
    """Run done() callbacks: posted to the wx thread while its main loop runs,
    else here (before and after the loop, and in the exit flush, nothing posted
    to wx would run)."""
    wx = sys.modules.get("wx")
    for callback in callbacks:
        try:
            app = wx.GetApp() if wx else None
            if app is None or not app.IsMainLoopRunning() or wx.IsMainThread():
                callback()
            else:
                wx.CallAfter(callback)
        except Exception:
            logging.exception("[settings] a callback of a shared write failed")


def anything_held() -> bool:
    with _queues_lock:
        queues = list(_queues.values())
    return any(queue.items() for queue in queues)


def flush_all(deadline: float = None):
    """Write every held change before the process ends, all of them within one
    *deadline* (time.monotonic()), however many another account keeps out."""
    if deadline is None:
        deadline = time.monotonic() + EXIT_FLUSH_SECONDS
    with _queues_lock:
        queues = list(_queues.values())
    for queue in queues:
        try:
            queue.flush(max(0.0, deadline - time.monotonic()))
        except Exception as exc:
            logging.error("[settings] a shared file was left unwritten at exit: %s errno=%s",
                          type(exc).__name__, getattr(exc, "errno", None))


atexit.register(flush_all)
