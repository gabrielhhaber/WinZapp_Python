"""A new message never takes a whole page of rows off the open conversation."""

from main_window.message_rules import trim_resident_records


def test_a_closed_chat_keeps_the_newest_up_to_the_cap():
    records = list(range(25))
    trim_resident_records(records, False, 10)
    assert records == list(range(15, 25))


def test_the_pages_loaded_in_the_open_chat_stay():
    records = list(range(25))       # 24 loaded, one just arrived
    trim_resident_records(records, True, 10)
    assert records == list(range(1, 25))


def test_the_open_chat_does_not_grow_by_itself():
    records = list(range(24))
    for new in range(24, 200):
        records.append(new)
        trim_resident_records(records, True, 10)
        assert len(records) == 24
    assert records[-1] == 199


def test_the_open_chat_below_the_cap_fills_up_to_it_and_stops():
    records = []
    for new in range(50):
        records.append(new)
        trim_resident_records(records, True, 10)
    assert records == list(range(40, 50))
