"""A log file handler that reports its own slow writes.

Every ``logging`` call writes and flushes log.log on the calling thread,
under the handler's lock, often the UI thread. On a slow or busy disk, or
with an antivirus scanning every write, one line can take long enough to
freeze the window, and a worker writing a long line makes the UI wait for
the lock too. Nothing else in the log could show that, so the handler times
itself: the lock wait, the formatting and the write.

Reported through ``ui_latency`` by thread (UI or worker), rate-limited, and
never re-entered: the report is itself a log line written by this handler.
"""

import logging
import threading
import time

from core import ui_latency

#: One log line taking longer than this, lock wait included.
SLOW_LOG_WRITE_SECONDS = 0.05

log_write_reporter = ui_latency.KeyedLatencyReporter(
    SLOW_LOG_WRITE_SECONDS, "log write ran long")

_local = threading.local()


class TimedFileHandler(logging.FileHandler):
    """``logging.FileHandler`` that reports a slow ``handle()``."""

    def handle(self, record):
        if getattr(_local, "reporting", False):
            return super().handle(record)
        started = time.monotonic()
        try:
            return super().handle(record)
        finally:
            elapsed = time.monotonic() - started
            if elapsed >= SLOW_LOG_WRITE_SECONDS:
                _local.reporting = True
                try:
                    thread = "UI thread" if ui_latency.on_main_thread() else "worker"
                    log_write_reporter.record(elapsed, thread)
                finally:
                    _local.reporting = False
