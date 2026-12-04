"""core/accessible_timing.py: timing the answers of accessible subclasses."""

from core import accessible_timing


def _fresh(monkeypatch):
    monkeypatch.setattr(accessible_timing, "_stats", {})


def test_install_times_answer_methods_and_keeps_results(monkeypatch):
    _fresh(monkeypatch)

    class Base:
        pass

    class Button(Base):
        def GetName(self, child):
            return ("ok", "name")

        def helper(self):
            return 1

    assert accessible_timing.install(Base) == 1
    assert Button().GetName(0) == ("ok", "name")
    assert Button().helper() == 1
    report = accessible_timing.take_report()
    assert len(report) == 1 and report[0].startswith("Button.GetName n=1 ")


def test_install_twice_wraps_once_and_picks_up_late_classes(monkeypatch):
    _fresh(monkeypatch)

    class Base:
        pass

    class First(Base):
        def GetState(self, child):
            return 1

    assert accessible_timing.install(Base) == 1
    assert accessible_timing.install(Base) == 0

    class Late(First):
        def GetRole(self, child):
            return 2

    assert accessible_timing.install(Base) == 1
    Late().GetRole(0)
    First().GetState(0)
    assert {line.split(" ")[0] for line in accessible_timing.take_report()} == {
        "Late.GetRole", "First.GetState"}


def test_report_is_busiest_first_and_starts_a_new_interval(monkeypatch):
    _fresh(monkeypatch)
    accessible_timing._record("A.GetName", 0.001)
    accessible_timing._record("B.GetName", 0.030)
    accessible_timing._record("B.GetName", 0.010)
    report = accessible_timing.take_report(limit=1)
    assert report == ["B.GetName n=2 avg=20.00ms max=30.0ms"]
    assert accessible_timing.take_report() == []


def test_a_failing_answer_is_still_timed_and_raises(monkeypatch):
    _fresh(monkeypatch)

    class Base:
        pass

    class Broken(Base):
        def GetName(self, child):
            raise RuntimeError("gone")

    accessible_timing.install(Base)
    try:
        Broken().GetName(0)
    except RuntimeError:
        pass
    assert accessible_timing.take_report()[0].startswith("Broken.GetName n=1")
