"""core/gc_pauses.py: slow garbage collections are queued, then reported.

The gc callback can run inside any allocation, also while its thread holds
the log handler's lock or a reporter's, so it must never log: it only
queues, and the UI watchdog's thread writes the queue.
"""

import gc
import logging
import threading

import pytest

from core import gc_pauses
from core.ui_latency import KeyedLatencyReporter


@pytest.fixture(autouse=True)
def _clean_queue():
    gc_pauses._pending.clear()
    yield
    gc_pauses._pending.clear()


def _fake_clock(monkeypatch, *readings):
    values = iter(readings)
    monkeypatch.setattr(gc_pauses.time, "perf_counter", lambda: next(values))


def test_a_fast_collection_queues_nothing(monkeypatch):
    _fake_clock(monkeypatch, 10.0, 10.01)
    gc_pauses._on_gc("start", {"generation": 0})
    gc_pauses._on_gc("stop", {"generation": 0, "collected": 3})
    assert not gc_pauses._pending


def test_a_slow_collection_is_queued_not_logged(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    _fake_clock(monkeypatch, 10.0, 10.4)
    gc_pauses._on_gc("start", {"generation": 2})
    gc_pauses._on_gc("stop", {"generation": 2, "collected": 1234})
    assert not caplog.records
    elapsed, generation, on_ui, collected = gc_pauses._pending[0]
    assert round(elapsed, 3) == 0.4 and generation == 2 and collected == 1234
    assert on_ui is (threading.current_thread() is threading.main_thread())


def test_a_stop_without_its_start_is_ignored():
    gc_pauses._on_gc("stop", {"generation": 1, "collected": 0})
    assert not gc_pauses._pending


def test_report_pending_writes_by_generation_and_thread(caplog):
    caplog.set_level(logging.WARNING)
    reporter = KeyedLatencyReporter(gc_pauses.SLOW_GC_SECONDS, "garbage collection paused")
    gc_pauses._pending.append((0.35, 2, True, 900))
    gc_pauses._pending.append((0.2, 1, False, 10))
    assert gc_pauses.report_pending(reporter) == 2
    assert gc_pauses.report_pending(reporter) == 0
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "garbage collection paused [generation 2, UI thread]" in text
    assert "900 objects freed" in text
    assert "generation 1, worker" in text


def test_install_is_idempotent_and_reversible():
    gc_pauses.uninstall()
    try:
        gc_pauses.install()
        gc_pauses.install()
        assert gc.callbacks.count(gc_pauses._on_gc) == 1
        gc.collect()                      # a real collection runs the callback
    finally:
        gc_pauses.uninstall()
    assert gc_pauses._on_gc not in gc.callbacks


def test_the_watchdog_installs_it_and_drains_the_queue():
    import inspect

    from main import MainWindow
    source = inspect.getsource(MainWindow.start_ui_watchdog)
    assert "gc_pauses.install()" in source and "gc_pauses.report_pending()" in source
