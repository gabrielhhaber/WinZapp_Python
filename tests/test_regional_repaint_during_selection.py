"""A change of the Regional format while a mass selection is still being written.

main_window/regional_format.py writes the date of every message row again by the
route of the delivery receipts (_flush_status_repaints), at the moment a window
is activated; the markers of a mass selection are written in steps by
selection_steps.py. Both render a row from the state as it is when they write it,
so whichever comes last leaves the right text. These tests run the real chain and
the real flush over a recording list."""

from types import SimpleNamespace as NS

import pytest

from ui.conversation_panel import selection_steps as ss
from ui.conversation_panel.list_refresh import ListRefreshMixin

ROWS = 300


class _List:
    def __init__(self, panel):
        self.panel, self.focus, self.top = panel, 120, 100
        self.text = {i: panel.render(i) for i in range(ROWS)}
        self.sets, self.frozen, self.refreshed = [], 0, []

    def Freeze(self):
        self.frozen += 1

    def Thaw(self):
        self.frozen -= 1

    def GetItemText(self, i):
        return self.text[i]

    def SetItemText(self, i, text):
        self.text[i] = text
        self.sets.append((i, text))

    def RefreshItem(self, i):
        self.refreshed.append(i)

    def GetItemCount(self):
        return len(self.panel._sorted_messages)

    def GetFocusedItem(self):
        return self.focus

    def GetTopItem(self):
        return self.top

    def GetCountPerPage(self):
        return 20


def _panel():
    panel = NS(date="03/04", selected=set(), _selection_paint=None, _pending_status_repaints=set(),
               _status_repaint_timer=None, _chain_repaint_guard=None, conversation="c1")
    panel._sorted_messages = [{"key": {"id": f"m{i}"}} for i in range(ROWS)]
    panel.render = lambda i: f"m{i} {panel.date}" + (" selected" if f"m{i}" in panel.selected else "")
    panel._render_message_line = lambda msg, index=None, total=None: panel.render(index)
    panel._is_separator = lambda msg: False
    panel.messages_list = _List(panel)
    return panel


IDLE = []       # what the steps leave for the idle event, run by the tests


@pytest.fixture(autouse=True)
def _idle(monkeypatch):
    IDLE.clear()
    monkeypatch.setattr(ss, "run_when_idle", IDLE.append)


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]

    def tick():
        now[0] += 0.001                 # a row and a read of the clock: 1 ms
        return now[0]
    monkeypatch.setattr(ss, "_clock", tick)
    return now


def _select(panel, first, last, queue):
    ids = {f"m{i}" for i in range(first, last)}
    panel.selected |= ids
    ss.write_row_markers(panel, ids, schedule=queue.append)


def _regional_change(panel):
    """What repaint_dates does to the messages: every row asks for a repaint, then the flush runs."""
    panel.date = "04/03"
    panel._pending_status_repaints |= {m["key"]["id"] for m in panel._sorted_messages}
    ListRefreshMixin._flush_status_repaints(panel)


def _drain(queue):
    while queue:
        queue.pop(0)()


def test_every_row_ends_with_the_new_date_and_the_marker_of_the_selection(clock):
    panel, queue = _panel(), IDLE
    _select(panel, 50, 250, queue)
    assert queue                                    # the chain is still running
    queue.pop(0)()
    _regional_change(panel)
    _drain(queue)
    lst = panel.messages_list
    assert all(lst.text[i] == panel.render(i) for i in range(ROWS))
    assert lst.text[60] == "m60 04/03 selected" and lst.text[10] == "m10 04/03"


def test_focus_selection_and_the_freeze_are_left_as_they_were(clock):
    panel, queue = _panel(), IDLE
    _select(panel, 50, 250, queue)
    before = set(panel.selected)
    _regional_change(panel)
    _drain(queue)
    lst = panel.messages_list
    assert (lst.focus, lst.top) == (120, 100) and panel.selected == before and lst.frozen == 0


def test_a_selection_cleared_while_the_dates_are_repainted_leaves_no_marker(clock):
    panel, queue = _panel(), IDLE
    _select(panel, 0, 300, queue)
    queue.pop(0)()
    _regional_change(panel)
    cleared = set(panel.selected)
    panel.selected.clear()
    ss.write_row_markers(panel, cleared, schedule=queue.append)
    _drain(queue)
    assert all(panel.messages_list.text[i] == f"m{i} 04/03" for i in range(ROWS))


def test_a_step_that_comes_after_the_conversation_changed_writes_nothing(clock):
    panel, queue = _panel(), IDLE
    _select(panel, 50, 250, queue)
    _regional_change(panel)
    written = len(panel.messages_list.sets)
    panel._sorted_messages = [{"key": {"id": f"n{i}"}} for i in range(ROWS)]      # another conversation
    _drain(queue)
    assert len(panel.messages_list.sets) == written


def test_a_row_is_not_written_twice_with_the_same_text(clock):
    """The flush writes the rows that the chain still owes from the same state, so
    the chain no longer owes them: a screen reader is told once, not twice."""
    panel, queue = _panel(), IDLE
    _select(panel, 0, 300, queue)
    _regional_change(panel)
    _drain(queue)
    seen, repeated = {}, []
    for i, text in panel.messages_list.sets:
        if seen.get(i) == text:
            repeated.append(i)
        seen[i] = text
    assert not repeated
    assert all(panel.messages_list.text[i] == panel.render(i) for i in range(ROWS))


def test_the_chain_still_writes_rows_the_flush_did_not_reach(clock):
    """A row that is not in the batch of the flush (a receipt for a few messages) stays owed."""
    panel, queue = _panel(), IDLE
    _select(panel, 0, 300, queue)
    panel._pending_status_repaints |= {f"m{i}" for i in range(0, 100)}
    ListRefreshMixin._flush_status_repaints(panel)
    _drain(queue)
    assert all(panel.messages_list.text[i] == panel.render(i) for i in range(ROWS))


def test_a_flush_of_many_rows_is_written_in_steps_that_stay_under_the_budget(clock):
    panel = _panel()
    written_by_call = []
    lst = panel.messages_list
    panel.date = "04/03"
    panel._pending_status_repaints |= {m["key"]["id"] for m in panel._sorted_messages}
    before = len(lst.sets)
    ListRefreshMixin._flush_status_repaints(panel)
    written_by_call.append(len(lst.sets) - before)
    assert 0 < written_by_call[0] < ROWS and IDLE          # a first step now, the rest left for idle
    while IDLE:
        before = len(lst.sets)
        IDLE.pop(0)()
        written_by_call.append(len(lst.sets) - before)
    assert max(written_by_call) <= 60                       # 1 ms a row, a budget of 40 ms: never the whole list
    assert all(lst.text[i] == panel.render(i) for i in range(ROWS))
    assert len(lst.sets) == ROWS and lst.frozen == 0


def test_rows_that_are_right_already_are_not_set_again(clock):
    panel = _panel()
    panel._pending_status_repaints |= {m["key"]["id"] for m in panel._sorted_messages}
    ListRefreshMixin._flush_status_repaints(panel)
    while IDLE:
        IDLE.pop(0)()
    assert panel.messages_list.sets == [] and panel.messages_list.refreshed == []


def test_each_row_set_is_repainted_and_only_those(clock):
    panel = _panel()
    changed = {f"m{i}" for i in range(10)}
    panel._pending_status_repaints |= changed | {"m200"}
    original = panel.render
    panel.render = lambda i: original(i).replace("03/04", "04/03") if i < 10 else original(i)
    panel._render_message_line = lambda msg, index=None, total=None: panel.render(index)
    ListRefreshMixin._flush_status_repaints(panel)
    lst = panel.messages_list
    assert sorted(lst.refreshed) == sorted(i for i, _ in lst.sets) == list(range(10))


# ---------------------------------------------------------------- what else can happen meanwhile

def _guarded_panel():
    from core.chain_repaint_guard import ChainRepaintGuard
    panel = _panel()
    panel._chain_repaint_guard = ChainRepaintGuard()
    panel._chain_repaint_guard.arm()
    return panel


def _change_everything(panel):
    panel.date = "04/03"
    panel._pending_status_repaints |= {m["key"]["id"] for m in panel._sorted_messages}


def test_a_row_the_user_is_on_is_not_written_while_a_voice_sequence_runs(clock):
    panel = _guarded_panel()
    _change_everything(panel)
    ListRefreshMixin._flush_status_repaints(panel)          # a first step now, the rest left for idle
    panel.messages_list.focus = 250                          # the sequence moves focus after the flush
    while IDLE:
        IDLE.pop(0)()
    lst, guard = panel.messages_list, panel._chain_repaint_guard
    assert lst.text[250] == "m250 03/04"                      # left as it was: no speech over the audio
    assert "m250" in guard.parked
    assert lst.text[120] == "m120 03/04" and "m120" in guard.parked        # it had focus when the flush began
    assert all(lst.text[i] == panel.render(i) for i in range(ROWS) if i not in (120, 250))


def test_the_row_that_was_left_is_written_when_the_sequence_ends(clock):
    panel = _guarded_panel()
    _change_everything(panel)
    panel.messages_list.focus = 120
    ListRefreshMixin._flush_status_repaints(panel)
    while IDLE:
        IDLE.pop(0)()
    assert panel.messages_list.text[120] == "m120 03/04"
    panel._chain_repaint_guard.release()                      # what _release_chain_held_repaints does...
    panel._pending_status_repaints |= {"m120"}                # ...is another flush of the owed row
    ListRefreshMixin._flush_status_repaints(panel)
    assert panel.messages_list.text[120] == "m120 04/03"


def test_the_row_a_sequence_just_left_stays_parked_without_focus(clock):
    panel = _guarded_panel()
    panel._chain_repaint_guard.focus_moved_off("m77")        # the next voice message started by itself
    _change_everything(panel)
    panel.messages_list.focus = 5
    ListRefreshMixin._flush_status_repaints(panel)
    while IDLE:
        IDLE.pop(0)()
    assert panel.messages_list.text[77] == "m77 03/04" and "m77" in panel._chain_repaint_guard.parked


def test_without_a_voice_sequence_the_row_with_focus_is_written(clock):
    panel = _panel()
    panel._chain_repaint_guard = _guarded_panel()._chain_repaint_guard
    panel._chain_repaint_guard.release()
    _change_everything(panel)
    ListRefreshMixin._flush_status_repaints(panel)
    while IDLE:
        IDLE.pop(0)()
    assert panel.messages_list.text[120] == "m120 04/03"


def test_fifty_slow_rows_are_cut_by_the_budget_even_under_the_limit_of_sixty(clock):
    panel = _panel()
    now = clock

    def slow(msg, index=None, total=None):
        now[0] += 0.02                                        # a row of 20 ms: 50 of them are a second
        return panel.render(index)
    panel._render_message_line = slow
    panel.date = "04/03"
    panel._pending_status_repaints |= {f"m{i}" for i in range(50)}
    ListRefreshMixin._flush_status_repaints(panel)
    first = len(panel.messages_list.sets)
    assert 0 < first <= 4 and IDLE                            # the budget held the first call
    while IDLE:
        IDLE.pop(0)()
    assert len(panel.messages_list.sets) == 50 and all(
        panel.messages_list.text[i] == panel.render(i) for i in range(50))


def test_a_row_that_never_renders_is_given_up_after_a_few_tries(clock):
    panel = _panel()
    calls = {"n": 0}
    original = panel._render_message_line

    def broken(msg, index=None, total=None):
        if index == 10:
            calls["n"] += 1
            raise ValueError("odd message")
        return original(msg, index=index, total=total)
    panel._render_message_line = broken
    _change_everything(panel)
    ListRefreshMixin._flush_status_repaints(panel)
    for _ in range(200):
        if not IDLE:
            break
        IDLE.pop(0)()
    assert not IDLE and calls["n"] <= ss.MAX_ROW_TRIES + 1      # no endless loop
    assert all(panel.messages_list.text[i] == panel.render(i) for i in range(ROWS) if i != 10)


def test_older_messages_added_at_the_top_while_the_rows_are_written(clock):
    panel = _panel()
    _change_everything(panel)
    ListRefreshMixin._flush_status_repaints(panel)
    older = [{"key": {"id": f"old{i}"}} for i in range(20)]
    panel._sorted_messages = older + panel._sorted_messages  # a page of older messages: a new list
    lst = panel.messages_list
    lst.text = {k + 20: v for k, v in lst.text.items()}
    lst.text.update({i: f"old{i} 03/04" for i in range(20)})
    panel.render = lambda i: f"{panel._sorted_messages[i]['key']['id']} {panel.date}" + (
        " selected" if panel._sorted_messages[i]["key"]["id"] in panel.selected else "")
    lst.GetItemCount = lambda: len(panel._sorted_messages)
    for _ in range(200):
        if not IDLE:
            break
        IDLE.pop(0)()
    assert all(lst.text[i + 20] == panel.render(i + 20) for i in range(ROWS))      # no row got a neighbour's text


def test_messages_deleted_while_the_rows_are_written(clock):
    panel = _panel()
    _change_everything(panel)
    ListRefreshMixin._flush_status_repaints(panel)
    gone = {f"m{i}" for i in range(100, 130)}
    keep = [i for i in range(ROWS) if f"m{i}" not in gone]
    panel._sorted_messages = [panel._sorted_messages[i] for i in keep]
    lst = panel.messages_list
    lst.text = {n: lst.text[i] for n, i in enumerate(keep)}
    rendered = lambda n: f"{panel._sorted_messages[n]['key']['id']} {panel.date}"          # noqa: E731
    panel.render = rendered
    for _ in range(200):
        if not IDLE:
            break
        IDLE.pop(0)()
    assert all(lst.text[n] == rendered(n) for n in range(len(keep)))


def test_a_reaction_or_an_edit_while_the_rows_are_written_shows_in_the_row(clock):
    panel = _panel()
    _change_everything(panel)
    ListRefreshMixin._flush_status_repaints(panel)
    original = panel.render
    panel.render = lambda i: original(i) + (" reacted" if i == 250 else "")            # rendered from the state as it is
    panel._pending_status_repaints |= {"m250"}
    ListRefreshMixin._flush_status_repaints(panel)
    while IDLE:
        IDLE.pop(0)()
    assert panel.messages_list.text[250].endswith("reacted") and panel.messages_list.text[251] == panel.render(251)


def test_a_great_many_receipts_are_one_pass_each_not_a_pile_of_passes(clock):
    panel = _panel()
    for burst in range(30):
        panel._pending_status_repaints |= {f"m{(burst * 7 + k) % ROWS}" for k in range(10)}
        ListRefreshMixin._flush_status_repaints(panel)
    while IDLE:
        IDLE.pop(0)()
    assert panel.messages_list.sets == []                     # nothing differed: no event for a screen reader


def test_the_list_is_gone_when_a_step_runs_the_program_is_closing(clock):
    panel = _panel()
    _change_everything(panel)
    ListRefreshMixin._flush_status_repaints(panel)

    def gone(*args):
        raise RuntimeError("wrapped C/C++ object of type ListBox has been deleted")
    panel.messages_list.SetItemText = gone
    panel.messages_list.__class__.__bool__ = lambda self: False         # a deleted wx object is falsy
    try:
        for _ in range(200):
            if not IDLE:
                break
            IDLE.pop(0)()
    finally:
        del panel.messages_list.__class__.__bool__
    assert panel._selection_paint is None                       # the chain ended, nothing more is scheduled
    assert not IDLE


def test_the_language_changing_rewrites_every_row_once(clock):
    panel = _panel()
    original = panel.render
    panel.render = lambda i: original(i).replace("m", "M", 1)       # the words of the rows change
    panel._pending_status_repaints |= {m["key"]["id"] for m in panel._sorted_messages}
    ListRefreshMixin._flush_status_repaints(panel)
    while IDLE:
        IDLE.pop(0)()
    assert len(panel.messages_list.sets) == ROWS and len({i for i, _ in panel.messages_list.sets}) == ROWS


def test_a_row_the_user_arrives_on_while_owed_is_refreshed_and_respects_the_guard(clock):
    panel = _guarded_panel()
    _change_everything(panel)
    panel.messages_list.focus = 5
    ListRefreshMixin._flush_status_repaints(panel)
    chain = panel._selection_paint
    assert chain is not None and chain["refresh"] and "m200" in chain["guarded"]
    panel.messages_list.refreshed.clear()
    ss.write_owed_row(panel, 200)            # the user arrows onto a row the chain still owes
    assert panel.messages_list.text[200] == "m200 04/03" and 200 in panel.messages_list.refreshed


def test_a_row_the_user_selects_during_a_voice_sequence_gets_its_marker(clock):
    panel = _guarded_panel()
    _change_everything(panel)
    panel.messages_list.focus = 200
    ListRefreshMixin._flush_status_repaints(panel)          # the rest is left for idle, guarded
    panel.selected.add("m200")
    ss.write_row_markers(panel, {"m200"})                     # Ctrl+Space on the focused row
    assert panel.messages_list.text[200] == panel.render(200)
    assert "m250" in panel._selection_paint["guarded"]        # the other rows are still held
