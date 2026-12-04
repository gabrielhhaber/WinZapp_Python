"""core/ui_latency.py: slow pings and slow handlers reach the log, rate-limited."""

import logging

from core import ui_latency
from core.ui_latency import LatencyReporter, timed_handler


class _Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def _reporter(clock, gap=30.0):
    return LatencyReporter(0.25, "ping", gap=gap, clock=clock)


def test_fast_samples_write_nothing(caplog):
    caplog.set_level(logging.WARNING)
    assert _reporter(_Clock()).record(0.01) is False
    assert not caplog.records


def test_first_slow_sample_is_reported_with_its_milliseconds(caplog):
    caplog.set_level(logging.WARNING)
    assert _reporter(_Clock()).record(0.4, "message focus") is True
    text = caplog.records[0].getMessage()
    assert "[ui-latency]" in text and "message focus" in text and "400 ms" in text


def test_slow_samples_inside_the_gap_are_summed_up_in_the_next_line(caplog):
    caplog.set_level(logging.WARNING)
    clock = _Clock()
    reporter = _reporter(clock)
    assert reporter.record(0.3) is True
    clock.now += 5
    assert reporter.record(0.5) is False
    assert reporter.record(0.7) is False
    clock.now += 30
    assert reporter.record(0.3) is True
    text = caplog.records[-1].getMessage()
    assert "3 slow" in text and "700 ms" in text


def test_timed_handler_reports_a_slow_block(caplog):
    caplog.set_level(logging.WARNING)
    clock = _Clock()
    reporter = LatencyReporter(0.0, "handler", clock=clock)
    with timed_handler("focus", reporter):
        pass
    assert "focus" in caplog.records[0].getMessage()


def test_timed_handler_does_not_swallow_errors():
    reporter = LatencyReporter(10.0, "handler")
    try:
        with timed_handler("x", reporter):
            raise ValueError("boom")
    except ValueError:
        return
    raise AssertionError("the error was swallowed")


def test_module_reporters_use_the_documented_thresholds():
    assert ui_latency.ping_reporter._threshold == ui_latency.SLOW_PING_SECONDS
    assert ui_latency.handler_reporter._threshold == ui_latency.SLOW_HANDLER_SECONDS


def test_ping_stats_summary_and_new_interval():
    stats = ui_latency.PingStats()
    assert stats.take_summary() is None
    for ms in (10, 20, 30, 40, 100):
        stats.add(ms / 1000.0)
    count, median, p95, worst = stats.take_summary()
    assert (count, round(median), round(p95), round(worst)) == (5, 30, 100, 100)
    assert stats.take_summary() is None


def test_ping_stats_line_formats_the_summary():
    assert ui_latency.ping_stats_line(None) == "[ui-census] main loop pings: none"
    assert (ui_latency.ping_stats_line((600, 1.234, 5.5, 31.4))
            == "[ui-census] main loop pings: n=600 median=1.2ms p95=5.5ms max=31ms")
