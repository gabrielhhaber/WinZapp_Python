"""The row markers of a big selection are written in steps, and end up exact."""

from types import SimpleNamespace

import pytest

from ui.conversation_panel import selection_steps as ss
from ui.conversation_panel.unread_separator import is_separator_row

#: What a row costs in the fake clock: the control writes one in a millisecond,
#: so a step of FIRST_STEP_ROWS rows is as long as the whole block allowed.
ROW_SECONDS = 0.001


class _Clock:
    now = 0.0

    def __call__(self):
        return self.now


CLOCK = _Clock()


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    CLOCK.now = 0.0
    monkeypatch.setattr(ss, "_clock", CLOCK)
    return CLOCK


class _List:
    def __init__(self):
        self.texts = {}
        self.base = {}              # what each row shows before anything is written
        self.writes = []
        self.frozen = 0
        self.row_seconds = ROW_SECONDS

    focused = -1

    def GetFocusedItem(self):
        return self.focused

    def GetItemCount(self):
        return len(self.base) + 1           # and the separator

    def Freeze(self):
        self.frozen += 1

    def Thaw(self):
        self.frozen -= 1

    def GetItemText(self, i):
        return self.texts.get(i, self.base.get(i, ""))

    def SetItemText(self, i, text):
        assert self.frozen == 1, "rows are set inside Freeze()/Thaw()"
        self.texts[i] = text
        self.writes.append(i)
        CLOCK.now += self.row_seconds


class _Panel:
    def __init__(self, n, with_separator=True):
        self.selected_messages = set()
        self._selection_paint = None
        self.messages_list = _List()
        rows = [{"key": {"id": f"m{i}"}} for i in range(n)]
        if with_separator:
            rows.insert(3, {"_type": "unread_separator"})
        self._sorted_messages = rows
        self.messages_list.base = {i: r["key"]["id"] for i, r in enumerate(rows) if "key" in r}

    def _render_message_line(self, msg, index, total):
        mid = (msg.get("key") or {}).get("id")
        return f"{mid}{' selected' if mid in self.selected_messages else ''}"


class _Loop:
    def __init__(self):
        self.queue = []
        self.lengths = []           # seconds each step held the window thread

    def schedule(self, fn):
        self.queue.append(fn)

    def run(self):
        steps = 0
        while self.queue:
            started = CLOCK.now
            self.queue.pop(0)()
            self.lengths.append(CLOCK.now - started)
            steps += 1
        return steps




def _ids(panel):
    return {m["key"]["id"] for m in panel._sorted_messages if "key" in m}


def test_a_small_selection_is_written_at_once():
    p, loop = _Panel(30), _Loop()
    p.selected_messages = {"m1", "m2"}
    ss.write_row_markers(p, {"m1", "m2"}, schedule=loop.schedule)
    assert not loop.queue and p._selection_paint is None
    assert sorted(p.messages_list.texts.values()) == ["m1 selected", "m2 selected"]


def test_a_big_selection_goes_in_steps_and_every_row_is_written_once():
    p, loop = _Panel(2000), _Loop()
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    assert len(p.messages_list.writes) <= ss.FIRST_STEP_ROWS    # the first step only
    assert loop.run() > 1
    assert len(p.messages_list.writes) == 2000
    assert len(set(p.messages_list.writes)) == 2000
    assert all(t.endswith("selected") for t in p.messages_list.texts.values())
    assert p._selection_paint is None


def test_the_separator_is_never_written():
    p, loop = _Panel(500), _Loop()
    ss.write_row_markers(p, _ids(p), schedule=loop.schedule)
    loop.run()
    assert 3 not in p.messages_list.texts


def test_a_toggle_back_during_the_steps_ends_with_the_final_state():
    p, loop = _Panel(1000), _Loop()
    everything = _ids(p)
    p.selected_messages = set(everything)
    ss.write_row_markers(p, set(everything), schedule=loop.schedule)
    p.selected_messages.clear()                  # Ctrl+Shift+Space again at once
    ss.write_row_markers(p, set(everything), schedule=loop.schedule)
    loop.run()
    assert not any(t.endswith("selected") for t in p.messages_list.texts.values())
    assert all(p.messages_list.GetItemText(i) == m["key"]["id"]
               for i, m in enumerate(p._sorted_messages) if "key" in m)


def test_ids_added_meanwhile_join_the_running_chain():
    p, loop = _Panel(1000), _Loop()
    first = {f"m{i}" for i in range(500)}
    p.selected_messages = set(first)
    ss.write_row_markers(p, set(first), schedule=loop.schedule)
    p.selected_messages.add("m900")
    ss.write_row_markers(p, {"m900"}, schedule=loop.schedule)
    loop.run()
    assert p.messages_list.texts[901] == "m900 selected"      # the separator shifts by one
    assert len(p.messages_list.texts) == 501


def test_a_list_replaced_under_the_chain_is_followed_to_its_last_row():
    # The pass that replaced it does not promise to have written the rows owed.
    p, loop = _Panel(1000), _Loop()
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    p._sorted_messages = list(p._sorted_messages)
    loop.run()
    assert len(p.messages_list.texts) == 1000
    assert all(t.endswith("selected") for t in p.messages_list.texts.values())
    assert p._selection_paint is None


def test_leaving_the_conversation_ends_the_chain():
    p, loop = _Panel(1000), _Loop()
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    written = len(p.messages_list.writes)
    p._selection_paint = None           # conversation_navigation.py, on open and on close
    loop.run()
    assert len(p.messages_list.writes) == written


def test_the_rows_of_another_conversation_are_never_written_by_the_old_chain():
    p, loop = _Panel(1000), _Loop()
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    written = len(p.messages_list.writes)
    p._sorted_messages = [{"key": {"id": f"other{i}"}} for i in range(1000)]
    loop.run()
    assert len(p.messages_list.writes) == written and p._selection_paint is None


def test_rows_that_moved_in_place_are_found_again():
    p, loop = _Panel(800), _Loop()
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    p._sorted_messages.insert(0, {"key": {"id": "new"}})     # a message arrived above
    loop.run()
    assert {t for t in p.messages_list.texts.values()} >= {"m799 selected", "m0 selected"}
    assert all(t.endswith("selected") for t in p.messages_list.texts.values())


def test_a_failing_step_ends_cleanly():
    p, loop = _Panel(500), _Loop()
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    p.messages_list.SetItemText = lambda *a: (_ for _ in ()).throw(RuntimeError("destroyed"))
    loop.run()
    assert p._selection_paint is None


def test_the_row_the_user_is_on_is_written_first():
    p, loop = _Panel(5000), _Loop()
    p.messages_list.focused = 4000
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    assert p.messages_list.writes[0] == 4000
    assert 4000 in p.messages_list.writes[:ss.FIRST_STEP_ROWS]


def test_the_row_the_user_moves_to_goes_first_in_the_next_step():
    p, loop = _Panel(5000), _Loop()
    p.messages_list.focused = 10
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    written = len(p.messages_list.writes)
    p.messages_list.focused = 4000
    loop.queue.pop(0)()
    assert p.messages_list.writes[written] == 4000


def test_the_row_that_receives_the_focus_is_written_before_it_is_read_and_only_once():
    p, loop = _Panel(5000), _Loop()
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    ss.write_owed_row(p, 4000)
    assert p.messages_list.GetItemText(4000).endswith("selected")
    loop.run()
    assert p.messages_list.writes.count(4000) == 1 and len(p.messages_list.texts) == 5000


def test_a_focus_raised_from_inside_a_pass_or_with_no_chain_writes_nothing():
    p, loop = _Panel(5000), _Loop()
    p.selected_messages = _ids(p)
    ss.write_owed_row(p, 4000)                  # no chain
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    p._row_id_index = {}
    ss.write_owed_row(p, 4000)                  # a pass over the rows is running
    p._row_id_index = None
    for index in (-1, 3, 999_999, None):        # no row, the separator, the typing row
        ss.write_owed_row(p, index)
    assert 4000 not in p.messages_list.writes
    p._render_message_line = lambda *a, **k: 1 / 0
    ss.write_owed_row(p, 4000)                  # it fails: the chain still owes it
    assert "m3999" in p._selection_paint["owed"]


def test_a_deletion_during_the_steps_leaves_no_row_unmarked():
    p, loop = _Panel(2000), _Loop()
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    gone = p._sorted_messages.pop(0)
    p.selected_messages.discard(gone.get("key", {}).get("id"))
    loop.run()
    marked = {t for t in p.messages_list.texts.values()}
    assert all(t.endswith("selected") for t in marked)
    assert "m1999 selected" in marked
    assert p._selection_paint is None


def test_a_row_that_cannot_be_rendered_is_logged_once_and_given_up(caplog):
    p, loop = _Panel(500), _Loop()
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    p._render_message_line = lambda *a, **k: 1 / 0
    with caplog.at_level("WARNING"):
        loop.run()
    assert caplog.text.count("could not be rendered") == 1
    assert "ZeroDivisionError" in caplog.text and "m1" not in caplog.text   # no row data
    assert p._selection_paint is None


def _odd_row(p, bad_id, failures):
    """Make the render of *bad_id* raise *failures* times (None: always)."""
    real, seen = p._render_message_line, {"n": 0}

    def render(msg, index, total):
        if msg["key"]["id"] == bad_id and (failures is None or seen["n"] < failures):
            seen["n"] += 1
            raise ValueError("odd row")
        return real(msg, index=index, total=total)
    p._render_message_line = render


def test_a_runtime_error_of_one_row_is_a_row_failure_not_a_dead_list():
    p, loop = _Panel(1500), _Loop()
    p.selected_messages = _ids(p)
    real, seen = p._render_message_line, {"n": 0}

    def render(msg, index, total):
        if msg["key"]["id"] == "m3" and not seen["n"]:
            seen["n"] += 1
            raise RuntimeError("dictionary changed size during iteration")
        return real(msg, index=index, total=total)
    p._render_message_line = render
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    loop.run()
    assert len(p.messages_list.texts) == 1500
    assert all(t.endswith("selected") for t in p.messages_list.texts.values())
    assert p._selection_paint is None


def test_a_dead_list_ends_the_chain_quietly(caplog):
    p, loop = _Panel(1500), _Loop()
    p.selected_messages = _ids(p)

    def render(msg, index, total):
        raise RuntimeError("wrapped C/C++ object of type ListCtrl has been deleted")
    p._render_message_line = render
    p.messages_list = type("Dead", (_List,), {"__bool__": lambda self: False})()
    with caplog.at_level("WARNING"):
        ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
        loop.run()
    assert p._selection_paint is None
    assert "could not be rendered" not in caplog.text


def test_a_row_that_fails_once_does_not_stop_the_others_and_is_tried_again(caplog):
    p, loop = _Panel(1500), _Loop()
    p.selected_messages = _ids(p)
    _odd_row(p, "m3", 1)                       # it fails in the very first step
    with caplog.at_level("WARNING"):
        ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
        loop.run()
    assert len(p.messages_list.texts) == 1500
    assert all(t.endswith("selected") for t in p.messages_list.texts.values())
    assert caplog.text.count("could not be rendered") == 1
    assert p._selection_paint is None


def test_a_row_that_always_fails_leaves_the_rest_exact_and_the_chain_ended():
    p, loop = _Panel(1500), _Loop()
    p.selected_messages = _ids(p)
    _odd_row(p, "m700", None)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    loop.run()
    marked = [t for t in p.messages_list.texts.values() if t.endswith("selected")]
    assert len(marked) == 1499
    assert p._selection_paint is None


def test_no_stale_marker_is_left_when_a_row_fails_while_the_selection_is_cleared():
    p, loop = _Panel(1200), _Loop()
    everything = _ids(p)
    p.selected_messages = set(everything)
    ss.write_row_markers(p, set(everything), schedule=loop.schedule)
    loop.run()
    p.selected_messages.clear()
    _odd_row(p, "m5", 2)
    ss.write_row_markers(p, set(everything), schedule=loop.schedule)
    loop.run()
    assert not any(t.endswith("selected") for t in p.messages_list.texts.values())


def test_a_small_selection_whose_row_fails_is_finished_by_a_chain():
    p, loop = _Panel(100), _Loop()
    p.selected_messages = {"m1", "m2", "m3"}
    _odd_row(p, "m2", 1)
    ss.write_row_markers(p, {"m1", "m2", "m3"}, schedule=loop.schedule)
    assert p._selection_paint is not None and len(loop.queue) == 1
    loop.run()
    assert sorted(p.messages_list.texts.values()) == ["m1 selected", "m2 selected", "m3 selected"]
    assert p._selection_paint is None


def test_a_step_that_fails_as_a_whole_is_tried_again(monkeypatch):
    p, loop = _Panel(1000), _Loop()
    p.selected_messages = _ids(p)
    real, calls = ss.next_step_size, {"n": 0}

    def flaky(size, elapsed, *limits):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError("boom")
        return real(size, elapsed, *limits)
    monkeypatch.setattr(ss, "next_step_size", flaky)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    loop.run()
    assert len(p.messages_list.texts) == 1000
    assert all(t.endswith("selected") for t in p.messages_list.texts.values())
    assert p._selection_paint is None


def test_a_small_flag_repaint_is_written_at_once_and_frozen():
    p = _Panel(100)
    p.selected_messages = {"m1", "m2"}          # what the rows show is what the panel renders
    assert ss.repaint_rows(p, {"m1", "m2"}) == {"m1", "m2"}
    assert sorted(p.messages_list.texts.values()) == ["m1 selected", "m2 selected"]
    assert p._selection_paint is None and p.messages_list.frozen == 0      # SetItemText asserts Freeze


def test_a_small_flag_repaint_reports_only_the_rows_that_exist():
    p = _Panel(100)
    assert ss.repaint_rows(p, {"m1", "gone"}) == {"m1"}


def test_a_mass_flag_repaint_reports_the_rows_at_once_and_writes_in_steps():
    p, loop = _Panel(2000), _Loop()
    ids = _ids(p) | {"not-on-screen"}
    p.selected_messages = set(_ids(p))
    found = ss.repaint_rows(p, ids, schedule=loop.schedule)
    assert found == _ids(p)                         # the caller's fallback can decide now
    assert p._selection_paint is not None
    loop.run()
    assert len(p.messages_list.texts) == 2000
    assert all(t.endswith("selected") for t in p.messages_list.texts.values())


def test_a_selection_that_costs_little_is_written_in_one_call():
    p, loop = _Panel(1000), _Loop()
    p.messages_list.row_seconds = 0.00002            # 20 ms for all of it
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    assert not loop.queue and p._selection_paint is None
    assert len(p.messages_list.texts) == 1000


def test_a_selection_that_costs_much_goes_in_steps_that_stay_short():
    p, loop = _Panel(3000), _Loop()
    p.messages_list.row_seconds = 0.0002             # 600 ms for all of it
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    loop.run()
    assert len(p.messages_list.texts) == 3000
    assert len(loop.lengths) > 10
    assert max(loop.lengths) <= ss.BLOCK_SECONDS


def test_the_steps_follow_the_cost_of_the_control_not_a_row_count():
    cheap, dear = _Panel(6000), _Panel(6000)
    cheap.messages_list.row_seconds = 0.00005
    dear.messages_list.row_seconds = 0.0004
    steps = {}
    for name, p in (("cheap", cheap), ("dear", dear)):
        loop = _Loop()
        p.selected_messages = _ids(p)
        ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
        steps[name] = loop.run()
    assert steps["cheap"] < steps["dear"]


def test_rows_already_right_are_not_written_again():
    # select all, then clear the selection before the steps got far: the rows
    # not written yet already show the cleared text
    p, loop = _Panel(2000), _Loop()
    everything = _ids(p)
    p.selected_messages = set(everything)
    ss.write_row_markers(p, set(everything), schedule=loop.schedule)
    first = len(p.messages_list.writes)
    p.selected_messages.clear()
    ss.write_row_markers(p, set(everything), schedule=loop.schedule)
    loop.run()
    assert len(p.messages_list.writes) <= 2 * first          # not 2000 more rows
    assert not any(t.endswith("selected") for t in p.messages_list.texts.values())
    assert all(p.messages_list.GetItemText(i) == m["key"]["id"]
               for i, m in enumerate(p._sorted_messages) if "key" in m)


def test_a_row_that_is_wrong_is_written_when_it_is_owed_twice():
    p, loop = _Panel(1000), _Loop()
    everything = _ids(p)
    p.selected_messages = set(everything)
    ss.write_row_markers(p, set(everything), schedule=loop.schedule)
    loop.run()                                                # all marked
    p.selected_messages.clear()
    ss.write_row_markers(p, set(everything), schedule=loop.schedule)
    p.selected_messages = {"m900"}
    ss.write_row_markers(p, {"m900"}, schedule=loop.schedule)
    loop.run()
    marked = {t for t in p.messages_list.texts.values() if t.endswith("selected")}
    assert marked == {"m900 selected"}


def test_the_separator_rule_is_one():
    assert is_separator_row({"_type": "unread_separator"})
    assert is_separator_row({"_type": "empty_placeholder"})
    assert not is_separator_row({"key": {"id": "m1"}})
    assert not is_separator_row(None) and not is_separator_row("unread_separator")


# -- the chain and the real passes over the rows ---------------------------------

from tests.test_message_row_blocks import _BlockList, _RenderStub, _rows  # noqa: E402


class _TimedBlockList(_BlockList):
    focused = -1

    def GetFocusedItem(self):
        return self.focused

    def HasFocus(self):
        return False

    def SetItemText(self, index, text):
        super().SetItemText(index, text)
        CLOCK.now += ROW_SECONDS


class _SyncPanel(_RenderStub):
    """Rows written by the real _sync_message_rows()."""

    def __init__(self, rows):
        super().__init__([])
        self.messages_list = _TimedBlockList([])
        self.selected_messages = set()
        self._selection_paint = None
        self._sorted_messages = rows
        self._sync_message_rows([], rows)

    def _render_message_line(self, msg, index=None, total=None):
        from core.message_id_index import note_list_read
        text = super()._render_message_line(msg, index, total)
        if msg["key"]["id"] not in self.selected_messages:
            return text
        note_list_read(self)        # as the real renderer does for a selected row
        return text + " selected"

    def select(self, ids, loop):
        changed = self.selected_messages ^ set(ids)
        self.selected_messages = set(ids)
        ss.write_row_markers(self, changed, schedule=loop.schedule)

    def add_older_page(self, page):
        old, self._sorted_messages = self._sorted_messages, page + self._sorted_messages
        self._sync_message_rows(old, self._sorted_messages, older_page=True)

    def wrong_rows(self):
        return [m["key"]["id"] for m, shown in zip(self._sorted_messages, self.messages_list.rows)
                if shown != self._render_message_line(m)]


@pytest.mark.parametrize("clear", [False, True])
def test_a_page_of_older_messages_in_the_middle_leaves_no_row_with_the_marker_of_before(clear):
    # Shift+Home: the focus lands on the first row, which loads a page, in steps.
    loop, rows = _Loop(), _rows(1000, 2000)
    p = _SyncPanel(rows)
    p.select({m["key"]["id"] for m in rows}, loop)
    if clear:
        loop.run()
        p.select(set(), loop)
    for first in (900, 800, 700):
        assert p._selection_paint is not None
        p.add_older_page(_rows(first, first + 100))
        loop.queue.pop(0)()
    loop.run()
    assert p.wrong_rows() == [] and p._selection_paint is None


def test_the_oldest_rows_let_go_in_the_middle_leave_no_stale_marker(monkeypatch):
    from ui.conversation_panel.head_release import drop_released_head
    loop, rows = _Loop(), _rows(1000, 2000)
    p = _SyncPanel(rows)
    p.select({m["key"]["id"] for m in rows}, loop)
    loop.run()
    p.select(set(), loop)                       # Escape
    p.conversation, p._all_sorted_messages, p._messages_offset = {}, list(rows), 0
    p._row_position_suffix_active = lambda: False
    p._is_separator = is_separator_row
    p._recompute_unread_sep_idx = p._remember_expanded_window = lambda: None
    signature = lambda kept: ("chat", 0, 0, tuple((m["key"]["id"],) for m in kept))
    drop_released_head(p, signature(rows), signature(rows[300:]))
    assert len(p._sorted_messages) == 700       # the head went
    loop.run()
    assert p.wrong_rows() == [] and p._selection_paint is None


class _Rows(list):
    """Counts the passes made over the whole list."""
    passes = 0

    def __iter__(self):
        self.passes += 1
        return super().__iter__()

    def __reversed__(self):
        self.passes += 1
        return super().__reversed__()


class _NamedPanel(_SyncPanel):
    """Every row asks for the name of a sender nobody named."""
    main_window = SimpleNamespace(_normalize_jid=lambda jid: jid, _is_bad_contact_name=lambda name: False)

    def _render_message_line(self, msg, index=None, total=None):
        from ui.conversation_panel.message_rendering import newest_push_name
        return super()._render_message_line(msg, index, total) + newest_push_name(self, {"nobody"})


@pytest.mark.parametrize("panel_type, quotes", [(_SyncPanel, "m0005"), (_NamedPanel, None), (_SyncPanel, None)])
def test_the_list_is_not_read_again_for_every_row_nor_for_every_step(panel_type, quotes):
    loop, rows = _Loop(), _Rows(_rows(0, 1000, quotes=quotes) if quotes else _rows(0, 1000))
    p = panel_type(rows)
    rows.passes = 0
    p.select({m["key"]["id"] for m in rows}, loop)
    assert loop.run() > 5
    # One to find the rows of the selection, one for each map.
    assert rows.passes <= 3
    assert getattr(p, "_row_id_index", None) is None and getattr(p, "_row_push_index", None) is None
    assert not getattr(p, "_render_lookups", None)


def test_the_maps_of_the_steps_follow_rows_added_and_removed_in_place():
    rows = _rows(0, 10)
    chain = {}
    first = ss._maps(chain, rows)
    assert ss._maps(chain, rows) is first
    rows.pop(3)
    rows.append(_rows(20, 21)[0])           # the same length, another list of rows
    second = ss._maps(chain, rows)
    assert second is not first
    assert second["by_id"].get("m0003") == () and second["by_id"].get("m0020")
    assert ss._maps(chain, list(rows)) is not second


def test_a_long_row_selected_cleared_and_selected_again_ends_with_its_marker():
    """505 units with no marker, 514 with it: the list box reports both whole,
    and only the second passes the limit of the other control."""
    p, loop = _Panel(1000), _Loop()
    p._render_message_line = lambda msg, index, total: (
        "x" * 505 + (" selected" if msg["key"]["id"] in p.selected_messages else ""))
    p.messages_list.base = {i: "x" * 505 for i in range(1001)}
    everything = _ids(p)
    for selected in (everything, set(), everything):
        p.selected_messages = set(selected)
        ss.write_row_markers(p, set(everything), schedule=loop.schedule)
    loop.run()
    assert all(p.messages_list.GetItemText(i).endswith(" selected")
               for i, m in enumerate(p._sorted_messages) if "key" in m)


def test_the_focused_row_selected_while_a_chain_runs_does_not_wait_for_a_step():
    """Shift+Down moves the focus and then adds the row to the selection."""
    p, loop = _Panel(5000), _Loop()
    ss.write_row_markers(p, {f"m{i}" for i in range(3000)}, schedule=loop.schedule)
    p.messages_list.focused = 4000
    p.selected_messages = {"m3999"}
    ss.write_row_markers(p, {"m3999"}, schedule=loop.schedule)
    assert p.messages_list.GetItemText(4000) == "m3999 selected"


def test_a_focus_raised_while_a_row_is_being_removed_writes_nothing():
    p, loop = _Panel(5000), _Loop()
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    p.messages_list.GetItemCount = lambda: 5000         # one fewer than the rows
    ss.write_owed_row(p, 4000)
    assert 4000 not in p.messages_list.writes


def test_a_list_gone_before_it_is_frozen_leaves_no_map_behind():
    p, loop = _Panel(5000), _Loop()
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    p.messages_list.Freeze = lambda: (_ for _ in ()).throw(RuntimeError("deleted"))
    ss.write_owed_row(p, 4000)
    loop.run()
    assert getattr(p, "_row_id_index", None) is None and p._selection_paint is None


def test_the_focus_handler_writes_the_row_before_anything_else_reads_it(monkeypatch):
    """The real handler of the list, on a row a running chain still owes."""
    from ui.conversations import ConversationsPanel
    p, loop = _Panel(5000), _Loop()
    p.selected_messages = _ids(p)
    ss.write_row_markers(p, set(p.selected_messages), schedule=loop.schedule)
    shown = []
    p.__class__ = type("_Handled", (_Panel,), {
        "__getattr__": lambda self, name: None,
        "selection_sound": SimpleNamespace(play=lambda: None),
        "_unread_sep_idx": -1,
        "_is_separator": staticmethod(is_separator_row),
        "_should_dismiss_unread_separator": lambda self, *a, **k: False,
        "_update_focused_row_controls": lambda self, idx, **k: shown.append(
            self.messages_list.GetItemText(idx))})
    ConversationsPanel._on_message_focused(
        p, SimpleNamespace(GetIndex=lambda: 4000, Skip=lambda: None))
    assert shown == ["m3999 selected"]
