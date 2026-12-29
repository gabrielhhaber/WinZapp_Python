"""The time of one call of the selection steps is held by the clock, not by the estimate.

selection_steps estimates what a row costs from the step before, and sizes the
next step from it. An estimate is wrong when the cost changes, so _write also
stops a step when BLOCK_SECONDS have passed. Here the clock is a fake one that
only moves when a row is set (or the list is thawed), by a cost the test
chooses row by row, so what is checked is the same on every machine: how long
a call held the window thread, whatever the rows cost. A call can be longer
than the budget by the one row it was in (nothing here interrupts a row), so
the bound of every test is BLOCK_SECONDS plus the dearest single row."""

import random

import pytest

from ui.conversation_panel import selection_steps as ss

EPS = 1e-9
CHEAP = 0.0001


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
        self.base = {}
        self.writes = []
        self.frozen = 0
        self.cost_of = lambda i: CHEAP
        self.thaw_seconds = 0.0
        self.fail_at_write = None       # the n-th SetItemText raises once

    def GetFocusedItem(self):
        return -1

    def Freeze(self):
        self.frozen += 1

    def Thaw(self):
        self.frozen -= 1
        CLOCK.now += self.thaw_seconds

    def GetItemText(self, i):
        return self.texts.get(i, self.base.get(i, ""))

    def SetItemText(self, i, text):
        assert self.frozen == 1, "rows are set inside Freeze()/Thaw()"
        if self.fail_at_write is not None and len(self.writes) == self.fail_at_write:
            self.fail_at_write = None
            raise ValueError("synthetic fault in the middle of a step")
        self.texts[i] = text
        self.writes.append(i)
        CLOCK.now += self.cost_of(i)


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

    def ids(self):
        return {m["key"]["id"] for m in self._sorted_messages if "key" in m}

    def exact(self):
        return all(self.messages_list.GetItemText(i) == self._render_message_line(m, i, 0)
                   for i, m in enumerate(self._sorted_messages) if "key" in m)


class _Loop:
    """The idle loop: one step at a time. Records what each step held the window
    thread for and how many rows it set."""

    def __init__(self, panel):
        self.panel = panel
        self.queue = []
        self.steps = []             # (seconds, rows set)

    def schedule(self, fn):
        self.queue.append(fn)

    def one(self):
        started, rows = CLOCK.now, len(self.panel.messages_list.writes)
        self.queue.pop(0)()
        self.steps.append((CLOCK.now - started, len(self.panel.messages_list.writes) - rows))

    def run(self, limit=100000):
        while self.queue:
            self.one()
            assert len(self.steps) < limit, "the steps never end"

    @property
    def longest(self):
        return max(s for s, _ in self.steps) if self.steps else 0.0


def _select_all(panel, loop):
    """The key: select every row. Returns how long the call itself held the thread."""
    panel.selected_messages = panel.ids()
    started = CLOCK.now
    ss.write_row_markers(panel, set(panel.selected_messages), schedule=loop.schedule)
    return CLOCK.now - started


def _no_row_twice(panel):
    writes = panel.messages_list.writes
    assert len(writes) == len(set(writes))


def test_a_slow_first_step_is_cut_by_the_clock():
    p = _Panel(700)
    p.messages_list.cost_of = lambda i: 0.02        # 40 rows would be 800 ms
    loop = _Loop(p)
    first = _select_all(p, loop)
    bound = ss.BLOCK_SECONDS + 0.02 + EPS
    assert first <= bound
    loop.run()
    assert loop.longest <= bound
    assert all(rows >= 1 for _, rows in loop.steps)             # every step made progress
    assert p.exact() and p._selection_paint is None
    _no_row_twice(p)


def test_cheap_rows_then_very_dear_ones_do_not_overrun_by_the_ratio():
    p = _Panel(700)
    p.messages_list.cost_of = lambda i: CHEAP if i < 100 else 0.01
    loop = _Loop(p)
    first = _select_all(p, loop)
    loop.run()
    bound = ss.BLOCK_SECONDS + 0.01 + EPS
    assert max(first, loop.longest) <= bound
    assert p.exact()
    _no_row_twice(p)


def test_dear_rows_then_cheap_ones_find_their_speed_again():
    p = _Panel(700)
    p.messages_list.cost_of = lambda i: 0.01 if i < 100 else 0.00005
    loop = _Loop(p)
    first = _select_all(p, loop)
    loop.run()
    assert max(first, loop.longest) <= ss.BLOCK_SECONDS + 0.01 + EPS
    assert len(loop.steps) < 60                  # not one tiny step per few rows to the end
    assert p.exact()
    _no_row_twice(p)


def test_a_cost_that_changes_at_random_is_held_by_the_clock():
    rng = random.Random(7)
    costs = {i: rng.choice((0.00005, 0.0003, 0.002, 0.012)) for i in range(2000)}
    p = _Panel(900)
    p.messages_list.cost_of = lambda i: costs[i]
    loop = _Loop(p)
    first = _select_all(p, loop)
    loop.run()
    assert max(first, loop.longest) <= ss.BLOCK_SECONDS + 0.012 + EPS
    assert p.exact()
    _no_row_twice(p)


def test_one_row_dearer_than_the_whole_budget_still_makes_progress():
    p = _Panel(700)
    p.messages_list.cost_of = lambda i: 0.5 if i == 300 else CHEAP
    loop = _Loop(p)
    first = _select_all(p, loop)
    loop.run()
    calls = [first] + [s for s, _ in loop.steps]
    assert sum(1 for s in calls if s > ss.BLOCK_SECONDS + CHEAP) == 1      # only the call with that row
    assert max(calls) <= ss.BLOCK_SECONDS + 0.5 + EPS
    assert p.exact()
    _no_row_twice(p)


def test_when_every_row_is_dearer_than_the_budget_each_step_sets_one_row():
    p = _Panel(100)
    p.messages_list.cost_of = lambda i: 0.1
    loop = _Loop(p)
    _select_all(p, loop)
    loop.run()
    assert all(rows == 1 for _, rows in loop.steps)
    assert len(p.messages_list.writes) == 100 and p.exact()


def test_a_small_selection_with_slow_rows_is_finished_by_a_chain():
    p = _Panel(50)                                # at or below SMALL_SELECTION_ROWS
    p.messages_list.cost_of = lambda i: 0.02
    loop = _Loop(p)
    first = _select_all(p, loop)
    assert first <= ss.BLOCK_SECONDS + 0.02 + EPS
    assert p._selection_paint is not None and loop.queue      # the rest is owed, not dropped
    loop.run()
    assert loop.longest <= ss.BLOCK_SECONDS + 0.02 + EPS
    assert p.exact() and p._selection_paint is None
    _no_row_twice(p)


def test_a_rest_wrongly_estimated_as_cheap_is_stopped_by_the_clock():
    p = _Panel(700)
    # the first rows are so cheap that the rest looks like it fits in the call
    p.messages_list.cost_of = lambda i: 0.00001 if i < 200 else 0.01
    loop = _Loop(p)
    first = _select_all(p, loop)
    assert ss.BLOCK_SECONDS <= first <= ss.BLOCK_SECONDS + 0.01 + EPS    # went on, and was cut
    loop.run()
    assert loop.longest <= ss.BLOCK_SECONDS + 0.01 + EPS
    assert p.exact()
    _no_row_twice(p)


def test_the_thaw_of_the_list_is_part_of_the_budget():
    # rows dear enough that the clock, not the estimate, ends every step: the
    # step before took 20 ms to thaw, so only 20 ms of the 40 are left for rows
    p = _Panel(300)
    p.messages_list.thaw_seconds = 0.02
    p.messages_list.cost_of = lambda i: 0.011
    loop = _Loop(p)
    _select_all(p, loop)
    loop.run()
    assert loop.longest <= ss.BLOCK_SECONDS + 0.011 + EPS    # 0.064 without the thaw deducted
    assert p.exact()


def test_a_small_selection_left_to_a_chain_writes_the_focused_row_first():
    p = _Panel(50)
    p.messages_list.cost_of = lambda i: 0.02
    p.messages_list.GetFocusedItem = lambda: 40
    loop = _Loop(p)
    _select_all(p, loop)
    loop.one()
    assert 40 in p.messages_list.writes
    loop.run()
    assert p.exact()


def test_clearing_the_selection_during_the_steps_leaves_no_stale_marker():
    p = _Panel(1500)
    p.messages_list.cost_of = lambda i: 0.001
    loop = _Loop(p)
    everything = p.ids()
    _select_all(p, loop)
    for _ in range(3):
        loop.one()
    p.selected_messages.clear()                                # Escape
    ss.write_row_markers(p, set(everything), schedule=loop.schedule)
    loop.run()
    assert not any(t.endswith("selected") for t in p.messages_list.texts.values())
    assert p.exact() and p._selection_paint is None
    assert len(p.messages_list.writes) <= 2 * len(everything)


def test_another_conversation_during_the_steps_ends_the_chain():
    p = _Panel(1500)
    p.messages_list.cost_of = lambda i: 0.001
    loop = _Loop(p)
    _select_all(p, loop)
    loop.one()
    loop.one()
    written = len(p.messages_list.writes)
    p._sorted_messages = [{"key": {"id": f"other{i}"}} for i in range(10)]
    loop.run()
    assert len(p.messages_list.writes) == written              # nothing written for the new list
    assert p._selection_paint is None


def test_selecting_and_clearing_again_and_again_ends_exact():
    p = _Panel(1200)
    p.messages_list.cost_of = lambda i: 0.001
    loop = _Loop(p)
    everything = sorted(p.ids())
    for chosen in (set(everything), set(), set(everything[:600]), set(), set(everything[300:900])):
        before = set(p.selected_messages)
        p.selected_messages = chosen
        ss.write_row_markers(p, before | chosen, schedule=loop.schedule)
        loop.one() if loop.queue else None
    loop.run()
    assert p.selected_messages == set(everything[300:900])
    assert p.exact() and p._selection_paint is None


def test_a_fault_in_the_middle_of_a_cut_step_loses_no_row_and_writes_none_twice():
    p = _Panel(700)
    p.messages_list.cost_of = lambda i: 0.002
    p.messages_list.fail_at_write = 5
    loop = _Loop(p)
    _select_all(p, loop)
    loop.run()
    assert p.exact() and p._selection_paint is None
    _no_row_twice(p)                # the rows set before the fault are not owed again


def test_a_small_flag_repaint_with_slow_rows_is_under_the_same_budget():
    p = _Panel(80)
    p.messages_list.cost_of = lambda i: 0.02
    p.selected_messages = {f"m{i}" for i in range(30)}
    loop = _Loop(p)
    started = CLOCK.now
    found = ss.repaint_rows(p, set(p.selected_messages), schedule=loop.schedule)
    assert found == p.selected_messages                         # which rows exist is known at once
    assert CLOCK.now - started <= ss.BLOCK_SECONDS + 0.02 + EPS
    assert p._selection_paint is not None and loop.queue         # the rest is owed
    loop.run()
    assert loop.longest <= ss.BLOCK_SECONDS + 0.02 + EPS
    assert p.exact() and p._selection_paint is None
    _no_row_twice(p)


def test_a_small_flag_repaint_that_cannot_render_a_row_raises_for_the_fallback():
    p = _Panel(20)

    def broken(msg, index, total):
        raise ValueError("synthetic")
    p._render_message_line = broken
    with pytest.raises(RuntimeError):
        ss.repaint_rows(p, {"m1", "m2"})
    assert p.messages_list.frozen == 0


def test_a_slow_small_repaint_joins_a_running_chain_instead_of_starting_another():
    p = _Panel(700)
    p.messages_list.cost_of = lambda i: 0.002
    loop = _Loop(p)
    _select_all(p, loop)
    chain = p._selection_paint
    p.messages_list.cost_of = lambda i: 0.02
    ss.repaint_rows(p, {f"m{i}" for i in range(50)}, schedule=loop.schedule)
    assert p._selection_paint is chain or p._selection_paint is None
    loop.run()
    assert p.exact() and p._selection_paint is None
