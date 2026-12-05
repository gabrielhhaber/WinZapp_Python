"""core/gil_probe.py: the summary of late wakes and the switch interval."""

import sys

from core import gil_probe


def _reset(monkeypatch):
    monkeypatch.setattr(gil_probe, "_samples", [])
    monkeypatch.setattr(gil_probe, "_started", False)


def test_summary_counts_late_wakes_and_starts_a_new_interval(monkeypatch):
    _reset(monkeypatch)
    for late in (0.0002, 0.0003, 0.0004, 0.006, 0.010):
        gil_probe._samples.append(late)
    wakes, median, p95, worst, late = gil_probe.take_summary()
    assert (wakes, round(median, 1), round(p95), round(worst), late) == (5, 0.4, 10, 10, 2)
    assert gil_probe.take_summary() is None


def test_summary_line_formats_both_cases():
    assert (gil_probe.summary_line(None, 0.005)
            == "[ui-census] gil probe (switch interval 5.0ms): none")
    line = gil_probe.summary_line((600, 0.3, 1.2, 9.0, 3), 0.0005)
    assert line == ("[ui-census] gil probe (switch interval 0.5ms): wakes=600 "
                    "median_late=0.30ms p95_late=1.20ms max_late=9.0ms late_over_4ms=3")


def test_apply_switch_interval_reports_previous_and_current(monkeypatch):
    original = sys.getswitchinterval()
    try:
        previous, current = gil_probe.apply_switch_interval(0.001)
        assert previous == original and abs(current - 0.001) < 1e-9
    finally:
        sys.setswitchinterval(original)


def test_probe_records_each_wake_until_shutdown(monkeypatch):
    _reset(monkeypatch)
    ticks = iter([0.0, 0.0071, 0.0071, 0.0121])
    state = {"stop": False, "wakes": 0}

    def sleep(_):
        state["wakes"] += 1
        if state["wakes"] == 2:
            state["stop"] = True

    started = []
    fake_threading = type("T", (), {"Thread": staticmethod(
        lambda target, **kw: type("W", (), {"start": lambda self: started.append(target)})())})
    monkeypatch.setattr(gil_probe, "threading", fake_threading)
    gil_probe.start_probe(lambda: state["stop"], sleep=sleep, clock=lambda: next(ticks))
    gil_probe.start_probe(lambda: state["stop"], sleep=sleep, clock=lambda: next(ticks))
    assert len(started) == 1
    started[0]()
    assert [round(s, 4) for s in gil_probe._samples] == [0.0021, 0.0]
