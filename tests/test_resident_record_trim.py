"""A new message never takes a whole page of rows off the open conversation, nor
makes the next refresh rebuild all of its rows."""

import pytest

from main_window.message_rules import trim_resident_records
from tests.test_message_list_refresh import _FakeList, _msg, _Stub
from ui.conversation_panel import head_release
from ui.conversations import ConversationsPanel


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


def test_a_block_with_a_message_in_use_waits_but_not_for_ever():
    records = [_msg(f"m{n}", ts=n) for n in range(51)]
    trim_resident_records(records, True, 10, lambda: {"m3"})
    assert len(records) == 51
    trim_resident_records(records, True, 10, lambda: {"m40"})
    assert [m["key"]["id"] for m in records] == [f"m{n}" for n in range(6, 51)]
    records = [_msg(f"m{n}", ts=n) for n in range(101)]
    trim_resident_records(records, True, 10, lambda: {"m3"})
    assert len(records) == 45


def test_a_newer_page_merged_in_front_does_not_make_a_cut_in_the_middle():
    """A page kept under the chat's other identifier comes in front as it is."""
    for on_screen, kept in ((True, 45), (False, 10)):
        records = [_msg(f"m{n}", ts=n) for n in (*range(40, 51), *range(40))]
        assert trim_resident_records(records, on_screen, 10) is on_screen
        assert [m["messageTimestamp"] for m in records] == list(range(51 - kept, 51))


# ── the rows of the block that went ──────────────────────────────────────────

class _List(_FakeList):
    """The classic list: a deleted row moves the focus of those below it."""

    def __init__(self):
        super().__init__()
        self.focus = -1
        self.deleted = 0
        self.written = []

    def GetFocusedItem(self):
        return self.focus

    def HasFocus(self):
        return True

    def DeleteItem(self, row):
        del self.rows[row]
        self.deleted += 1
        if self.focus > row:
            self.focus -= 1

    def GetItemText(self, row):
        return self.rows[row]

    def SetItemText(self, row, text):
        self.rows[row] = text
        self.written.append(row)


class _Panel(_Stub):
    """The real refresh over a list that counts what is done to it."""

    _recompute_unread_sep_idx = ConversationsPanel._recompute_unread_sep_idx
    _repaint_changed_rows_in_place = ConversationsPanel._repaint_changed_rows_in_place
    _set_message_row_texts = ConversationsPanel._set_message_row_texts
    _sorted_deduped_records = ConversationsPanel._sorted_deduped_records
    _reaction_map_from_sorted = ConversationsPanel._reaction_map_from_sorted
    _reaction_target_id = staticmethod(ConversationsPanel._reaction_target_id)

    def __init__(self, count, focus):
        super().__init__([_msg(f"m{n}", f"texto {n}", ts=n) for n in range(count)])
        self.messages_list = _List()
        self._messages_offset = 0
        self.refresh_messages_if_changed()
        self.populate_calls.clear()
        self.messages_list.focus = focus
        self.rendered = 0

    def _render_message_line(self, msg, index=None, total=None):
        self.rendered = getattr(self, "rendered", 0) + 1
        return super()._render_message_line(msg)

    def ids(self):
        return [m["key"]["id"] for m in self._sorted_messages]

    def in_step(self):
        return (self.messages_list.rows == [m["message"]["conversation"] for m in self._sorted_messages]
                and self.ids() == [m["key"]["id"] for m in self._records]
                and self._all_sorted_messages == self._sorted_messages
                and self._messages_signature_cache == self._messages_signature())


@pytest.fixture
def announced(monkeypatch):
    rows = []
    monkeypatch.setattr(head_release, "announce_row_focus", lambda lst, row: rows.append(row))
    return rows


def test_only_the_rows_that_went_are_deleted_and_the_reader_stays(announced):
    panel = _Panel(100, focus=90)
    del panel._records[:20]
    panel._records.append(_msg("new", "chegou", ts=200))
    panel.refresh_messages_if_changed()
    assert panel.populate_calls == [] and panel.in_step()
    assert panel.messages_list.deleted == 20
    assert panel.rendered <= 2                          # the new first row and the new message
    assert panel.ids()[panel.messages_list.focus] == "m90"
    assert announced == [70]
    assert panel._expanded_oldest_msg_id == "m20"
    panel.refresh_messages_if_changed()
    assert announced == [70] and panel.messages_list.deleted == 20


def test_the_cost_does_not_grow_with_the_rows_that_stay(announced):
    costs = set()
    for count in (100, 1000, 5000):
        panel = _Panel(count, focus=count - 1)
        del panel._records[:20]
        panel.refresh_messages_if_changed()
        costs.add((panel.rendered, panel.messages_list.deleted, len(panel.messages_list.written)))
        assert panel.populate_calls == [] and panel.in_step()
    assert len(costs) == 1


def test_a_receipt_that_came_with_the_cut_is_painted_in_place(announced):
    panel = _Panel(100, focus=99)
    del panel._records[:20]
    panel._records[-1] = {**panel._records[-1], "message": {"conversation": "editada"}}
    panel.refresh_messages_if_changed()
    assert panel.populate_calls == [] and panel.in_step()


@pytest.mark.parametrize("focus", [0, 19, 20])
def test_the_rebuild_places_the_reader_who_is_in_the_block(announced, focus):
    """Row 20 becomes the first one, whose focus event loads older messages."""
    panel = _Panel(100, focus=focus)
    del panel._records[:20]
    panel.refresh_messages_if_changed()
    assert panel.populate_calls == [True] and panel.messages_list.deleted == 0


def test_what_is_not_a_cut_of_the_head_still_rebuilds(announced):
    for spoil in (lambda records: records.pop(50),                       # one from the middle
                  lambda records: records.reverse(),
                  lambda records: records.append(_msg("m3", "voltou", ts=300))):
        panel = _Panel(100, focus=99)
        del panel._records[:20]
        spoil(panel._records)
        panel.refresh_messages_if_changed()
        assert panel.populate_calls == [True] and panel.messages_list.deleted == 0


def test_a_separator_among_the_rows_that_go_is_left_to_the_rebuild(announced):
    for at, rebuilt in ((10, True), (60, False)):
        panel = _Panel(100, focus=99)
        separator = {"_type": "unread_separator"}
        for rows in (panel._sorted_messages, panel._all_sorted_messages):
            rows.insert(at, separator)
        panel.messages_list.rows.insert(at, "não lidas")
        panel._unread_sep_idx = at
        del panel._records[:20]
        panel.refresh_messages_if_changed()
        assert bool(panel.populate_calls) is rebuilt
        if not rebuilt:
            assert panel._unread_sep_idx == 40 and panel.messages_list.rows[40] == "não lidas"


def test_rows_not_shown_yet_go_first(announced):
    """A page size smaller than the records: the window starts further down."""
    panel = _Panel(100, focus=59)
    panel._messages_offset = 40
    del panel._sorted_messages[:40], panel.messages_list.rows[:40]
    del panel._records[:20]
    panel.refresh_messages_if_changed()
    assert panel.populate_calls == [] and panel.messages_list.deleted == 0
    assert panel._messages_offset == 20 and len(panel._all_sorted_messages) == 80
    assert panel._all_sorted_messages[panel._messages_offset:] == panel._sorted_messages


def test_what_the_user_is_on_plays_or_selected_is_in_use():
    panel = _Panel(10, focus=4)
    panel._current_audio_id = "m1"
    panel.selected_messages = {"m2"}
    assert head_release.messages_in_use(panel) == {"m1", "m2", "m4"}
    panel.messages_list.focus = -1
    panel._current_audio_id = None
    panel.selected_messages = set()
    panel._is_loading_more = True
    assert head_release.messages_in_use(panel) == {"m0"}
    panel._is_loading_more = False
    assert head_release.messages_in_use(panel) == set()


def test_messages_in_a_very_long_open_chat_never_rebuild_it(announced):
    panel = _Panel(50, focus=49)
    panel.selected_messages = set()
    for new in range(50, 200):
        message = _msg(f"m{new}", f"texto {new}", ts=new)
        panel._records.append(message)
        trim_resident_records(panel._records, True, 10,
                              lambda: head_release.messages_in_use(panel))
        panel.refresh_messages_if_changed()
        panel.messages_list.focus = len(panel.messages_list.rows) - 1
        assert panel.in_step() and len(panel._records) <= 50
    assert panel.populate_calls == []
