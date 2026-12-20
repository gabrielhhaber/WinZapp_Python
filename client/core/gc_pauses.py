"""Garbage collector pauses long enough to freeze the UI.

A full collection walks every Python object, and with the hundreds of
thousands a long session holds it stops the thread that triggered it, often
the UI thread, for as long as that takes. Nothing in the log could tell such
a pause from any other freeze.

``gc.callbacks`` times every collection. The callback never logs: it can run
inside any allocation, also while its thread holds the log handler's or a
reporter's lock, and logging from there would deadlock. It only queues a
slow pause; ``report_pending()``, called from the UI watchdog's own thread,
writes them through ``ui_latency``.
"""

import collections
import gc
import threading
import time

from core import ui_latency

#: A collection that stops its thread longer than this.
SLOW_GC_SECONDS = 0.1

gc_reporter = ui_latency.KeyedLatencyReporter(SLOW_GC_SECONDS, "garbage collection paused")

_pending = collections.deque(maxlen=256)
_started = {}
_main_ident = threading.main_thread().ident
_installed = False


def _on_gc(phase, info):
    ident = threading.get_ident()
    if phase == "start":
        _started[ident] = time.perf_counter()
        return
    began = _started.pop(ident, None)
    if began is None:
        return
    elapsed = time.perf_counter() - began
    if elapsed >= SLOW_GC_SECONDS:
        _pending.append((elapsed, info.get("generation"), ident == _main_ident,
                         info.get("collected", 0)))


def install():
    """Start timing collections; safe to call more than once."""
    global _installed
    if not _installed:
        gc.callbacks.append(_on_gc)
        _installed = True


def uninstall():
    global _installed
    if _on_gc in gc.callbacks:
        gc.callbacks.remove(_on_gc)
    _installed = False


def report_pending(reporter=None):
    """Write the slow pauses queued since the last call; returns how many."""
    reporter = reporter or gc_reporter
    count = 0
    while True:
        try:
            elapsed, generation, on_ui, collected = _pending.popleft()
        except IndexError:
            return count
        count += 1
        thread = "UI thread" if on_ui else "worker"
        reporter.record(elapsed, f"generation {generation}, {thread}",
                        f"{collected} objects freed")
