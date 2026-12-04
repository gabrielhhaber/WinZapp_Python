"""Measures how late the wx main loop answers, and how long a UI handler runs.

The UI watchdog (``MainWindow.start_ui_watchdog``) only reports a stall past
two seconds, so a UI that answers every key 300 ms late (a screen reader then
speaking late, issue #992) leaves nothing in the log. This module keeps the
smaller delays: a ping that came back slowly, and a handler that ran long.

Pure, no wx: callers pass the clock readings. Each report is rate-limited and
carries only counts and milliseconds, never a JID, a name or a message.
"""

import logging
import time
from contextlib import contextmanager

#: A watchdog ping answered later than this is a slow answer, not a stall.
SLOW_PING_SECONDS = 0.25
#: A focus or key handler running longer than this is worth a line.
SLOW_HANDLER_SECONDS = 0.08
#: Minimum gap between two lines of the same kind.
REPORT_GAP_SECONDS = 30.0


class LatencyReporter:
    """Counts slow samples and writes one summary line per quiet period."""

    def __init__(self, threshold, label, gap=REPORT_GAP_SECONDS, clock=time.monotonic):
        self._threshold = threshold
        self._label = label
        self._gap = gap
        self._clock = clock
        self._count = 0
        self._worst = 0.0
        self._total = 0.0
        self._last_report = None

    def record(self, seconds, what=""):
        """Note one sample; log when it is slow and the gap has passed.
        Returns True when a line was written."""
        if seconds < self._threshold:
            return False
        self._count += 1
        self._total += seconds
        self._worst = max(self._worst, seconds)
        now = self._clock()
        if self._last_report is not None and now - self._last_report < self._gap:
            return False
        logging.warning(
            "[ui-latency] %s%s: %d slow in the last report window, worst %.0f ms, "
            "mean %.0f ms (threshold %.0f ms).",
            self._label, f" ({what})" if what else "", self._count,
            self._worst * 1000.0, self._total / self._count * 1000.0,
            self._threshold * 1000.0)
        self._last_report = now
        self._count = 0
        self._worst = 0.0
        self._total = 0.0
        return True


class PingStats:
    """Every watchdog ping's answer time, summed up once per census interval.

    ``LatencyReporter`` only keeps the pings slower than 250 ms; a loop that is
    uniformly 50 ms slower, enough for a screen reader to speak late, never
    shows there. The median and p95 do.
    """

    def __init__(self):
        self._samples = []

    def add(self, seconds):
        self._samples.append(seconds)

    def take_summary(self):
        """``(count, median ms, p95 ms, max ms)`` since the last call, or None."""
        samples, self._samples = self._samples, []
        if not samples:
            return None
        samples.sort()
        return (len(samples), samples[len(samples) // 2] * 1000.0,
                samples[min(len(samples) - 1, int(len(samples) * 0.95))] * 1000.0,
                samples[-1] * 1000.0)


def ping_stats_line(summary):
    """The census line for a ``PingStats.take_summary()`` result."""
    if summary is None:
        return "[ui-census] main loop pings: none"
    count, median, p95, worst = summary
    return (f"[ui-census] main loop pings: n={count} median={median:.1f}ms "
            f"p95={p95:.1f}ms max={worst:.0f}ms")


ping_stats = PingStats()
ping_reporter = LatencyReporter(SLOW_PING_SECONDS, "main loop answered a ping late")
handler_reporter = LatencyReporter(SLOW_HANDLER_SECONDS, "handler ran long")


@contextmanager
def timed_handler(name, reporter=None):
    """Time the ``with`` block and report it through *reporter* when slow."""
    reporter = reporter or handler_reporter
    started = time.monotonic()
    try:
        yield
    finally:
        reporter.record(time.monotonic() - started, name)
