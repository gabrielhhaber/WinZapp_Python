"""core/process_census.py: the growth line and the object snapshot."""

from collections import Counter

from core import process_census


def test_first_line_has_no_growth_part():
    line = process_census.growth_line(300, 350, 900, 1000, Counter(), None)
    assert line == ("[process-census] rss_mb=300 private_mb=350 "
                    "os_handles=900 py_objects=1000")


def test_line_lists_the_types_that_grew_most():
    baseline = (1000, Counter(dict=100, list=50, tuple=10))
    types = Counter(dict=400, list=60, tuple=10, Panel=7)
    line = process_census.growth_line(None, None, None, 1500, types, baseline)
    assert "rss_mb=n/a" in line and "since_first=+500" in line
    assert "top_growth=dict+300,list+10,Panel+7" in line


def test_line_omits_growth_when_nothing_grew():
    baseline = (1000, Counter(dict=100))
    line = process_census.growth_line(1, 2, 3, 990, Counter(dict=90), baseline)
    assert "since_first=-10" in line and "top_growth" not in line


def test_snapshot_counts_live_objects_by_type():
    class _Marker:
        pass
    keep = [_Marker() for _ in range(5)]
    total, types = process_census.snapshot()
    assert total > 0 and types["_Marker"] == 5 and keep


def test_read_process_numbers_is_all_none_off_windows(monkeypatch):
    monkeypatch.setattr(process_census.sys, "platform", "linux")
    assert process_census.read_process_numbers() == (None, None, None)


def test_handle_types_line_lists_the_biggest_first():
    line = process_census.handle_types_line({"Event": 40, "File": 90, "Key": 5})
    assert line == "[process-census] handle types: File=90, Event=40, Key=5"


def test_handle_types_line_without_data():
    assert process_census.handle_types_line(None) == "[process-census] handle types: n/a"


def test_handle_types_is_none_off_windows(monkeypatch):
    monkeypatch.setattr(process_census.sys, "platform", "linux")
    assert process_census.handle_types() is None
