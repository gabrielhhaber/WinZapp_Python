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


def test_handle_entry_layout_is_the_documented_40_bytes_on_64_bit():
    import ctypes
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        return
    entry = process_census._handle_entry()
    assert ctypes.sizeof(entry) == 40
    assert entry.ObjectTypeIndex.offset == 30
    assert process_census._handle_entry() is entry


def test_count_handle_rows_keeps_only_this_process_and_names_by_type():
    rows = [(7, 100, 1), (8, 101, 1), (7, 102, 1), (7, 103, 2)]
    names = {100: "File", 103: "Event"}
    counts = process_census.count_handle_rows(rows, 7, names.get)
    assert counts == {"File": 2, "Event": 1}


def test_a_failed_name_lookup_is_not_cached_for_the_whole_type():
    rows = [(7, 100, 5), (7, 101, 5), (7, 102, 5)]
    answers = {100: None, 101: "File", 102: "never asked"}
    asked = []

    def lookup(value):
        asked.append(value)
        return answers[value]

    counts = process_census.count_handle_rows(rows, 7, lookup)
    assert counts == {"type5": 1, "File": 2}
    assert asked == [100, 101]
