"""A new message never takes a whole page of rows off the open conversation, nor
makes the next refresh rebuild all of its rows."""

from main_window.message_rules import trim_resident_records
from tests.test_message_list_refresh import _msg, _Stub


def test_a_closed_chat_keeps_the_newest_up_to_the_cap():
    records = list(range(25))
    trim_resident_records(records, False, 10)
    assert records == list(range(15, 25))


def test_the_pages_loaded_in_the_open_chat_stay():
    records = list(range(25))       # 24 loaded, one just arrived
    trim_resident_records(records, True, 10)
    assert records == list(range(25))


def test_the_open_chat_is_bounded_and_lets_go_in_blocks():
    records, cuts = [], 0
    for new in range(1000):
        records.append(new)
        before = len(records)
        trim_resident_records(records, True, 10)
        cuts += len(records) < before
        assert len(records) <= 50
    assert records[-1] == 999
    assert cuts <= 1000 / 5


def test_messages_in_a_long_open_chat_do_not_rebuild_its_rows():
    """Cut one by one, each message changed the head of the list and every
    refresh went through all of the rows again."""
    panel = _Stub([_msg(f"m{n}", ts=n) for n in range(24)])
    panel.refresh_messages_if_changed()
    for new in range(24, 34):
        message = _msg(f"m{new}", ts=new)
        panel._records.append(message)
        trim_resident_records(panel._records, True, 10)
        panel._sorted_messages.append(message)      # painted live
        panel.messages_list.rows.append("oi")
        panel.refresh_messages_if_changed()
    assert panel.populate_calls == [True]           # only the first fill
