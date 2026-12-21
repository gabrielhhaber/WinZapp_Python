"""core/log_timing.py: a slow log write is reported once, without recursion.

Every logging call writes and flushes log.log on the calling thread, under
the handler's lock. A slow disk or an antivirus can make that freeze the UI,
and nothing else in the log can show it.
"""

import logging
import threading
import time

import pytest

from core import log_timing
from core.ui_latency import KeyedLatencyReporter


@pytest.fixture
def reporter(monkeypatch):
    fresh = KeyedLatencyReporter(log_timing.SLOW_LOG_WRITE_SECONDS, "log write ran long")
    monkeypatch.setattr(log_timing, "log_write_reporter", fresh)
    return fresh


@pytest.fixture
def logger(tmp_path):
    handler = log_timing.TimedFileHandler(str(tmp_path / "log.log"), mode="w",
                                          encoding="utf-8")
    log = logging.getLogger("test_log_timing")
    log.propagate = False
    log.setLevel(logging.INFO)
    log.addHandler(handler)
    yield log, handler, tmp_path / "log.log"
    log.removeHandler(handler)
    handler.close()


def _slow_flush(handler, seconds):
    original = handler.flush

    def flush():
        time.sleep(seconds)
        original()
    handler.flush = flush


def test_a_fast_write_reports_nothing(logger, reporter):
    log, _handler, path = logger
    log.info("hello")
    assert not reporter._reporters
    assert "hello" in path.read_text(encoding="utf-8")


def test_a_slow_write_is_reported_by_thread(logger, reporter, caplog):
    log, handler, _path = logger
    _slow_flush(handler, 0.08)
    caplog.set_level(logging.WARNING)
    log.info("slow line")
    assert "UI thread" in reporter._reporters
    assert any("log write ran long [UI thread]" in r.getMessage() for r in caplog.records)


def test_the_report_does_not_time_itself(logger, reporter, monkeypatch):
    """The report is a log line written by the same handler: timing it again
    would recurse while the reporter's lock is held."""
    log, handler, path = logger
    _slow_flush(handler, 0.08)
    recorded = []
    real_record = reporter.record

    def record(seconds, key, what=""):
        recorded.append(key)
        log.warning("report line")          # goes back through the same handler
        return real_record(seconds, key, what)

    monkeypatch.setattr(reporter, "record", record)
    log.info("slow line")
    assert recorded == ["UI thread"]
    assert "report line" in path.read_text(encoding="utf-8")


def test_a_worker_write_is_reported_apart(logger, reporter):
    log, handler, _path = logger
    _slow_flush(handler, 0.08)
    worker = threading.Thread(target=lambda: log.info("from a worker"))
    worker.start()
    worker.join(5)
    assert "worker" in reporter._reporters


def test_the_app_log_uses_the_timed_handler():
    import inspect

    import main
    assert "TimedFileHandler(" in inspect.getsource(main.setup_logging)
