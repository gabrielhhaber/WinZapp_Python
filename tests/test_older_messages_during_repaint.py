"""Older messages added in steps while the rows are being repainted or marked.

A page of older messages (prepend_steps.py) replaces the list of rows and moves
every shown row down; the repaint of a Regional format change, a mass selection
and a voice-message sequence write rows in the idle steps of selection_steps.py.
The two kinds of step alternate on the event loop in any order. Whatever the
order, every row must end with the text of its own message (no row with a
neighbour's text), the markers of the selection must be right, the row the
user is on must stay the same message, and a row parked for the voice sequence
must wait for it. The control here is a list of texts that grows at the top, as
the real one does, and the real run_prepend_steps and the real flush run."""

import random
from types import SimpleNamespace as NS

import pytest

from core.chain_repaint_guard import ChainRepaintGuard
from tests.test_history_window_preservation import _chat, _msg
from ui.conversation_panel import prepend_steps as ps
from ui.conversation_panel import selection_steps as ss
from ui.conversation_panel.list_refresh import ListRefreshMixin

RESIDENT = 120
OLDER = 330


class _Control:
    """A list of the texts of its rows; rows added above the focused one move it down."""

    def __init__(self, panel):
        self.panel, self.texts, self.focus = panel, [], 0
        self.sets, self.refreshed, self.frozen = [], [], 0

    def Freeze(self):
        self.frozen += 1

    def Thaw(self):
        self.frozen -= 1

    def GetItemCount(self):
        return len(self.texts)

    def GetItemText(self, i):
        return self.texts[i]

    def SetItemText(self, i, text):
        if not 0 <= i < len(self.texts):
            raise IndexError(i)
        self.texts[i] = text
        self.sets.append(i)

    def RefreshItem(self, i):
        self.refreshed.append(i)

    def GetFocusedItem(self):
        return self.focus

    def GetTopItem(self):
        return max(0, self.focus - 5)

    def GetCountPerPage(self):
        return 20

    def Focus(self, i):
        self.focus = i

    def Select(self, i, on=True):
        pass

    def EnsureVisible(self, i):
        pass


def _text(panel, msg):
    mid = msg["key"]["id"]
    return f"{mid} {panel.date}" + (" selected" if mid in panel.selected else "")


def _panel():
    resident = [_msg(f"r{i:03d}") for i in range(RESIDENT)]
    panel = NS(date="03/04", selected=set(), _selection_paint=None, _pending_status_repaints=set(),
               _status_repaint_timer=None, _chain_repaint_guard=None, conversation=_chat(records=list(resident)),
               _sorted_messages=list(resident), _all_sorted_messages=list(resident), _messages_offset=0,
               _is_loading_more=True, _prepend_chain=None, _prepend_steps_pending=False)
    panel._render_message_line = lambda msg, index=None, total=None: _text(panel, msg)
    panel._is_separator = lambda msg: False
    panel._recompute_unread_sep_idx = lambda: None
    panel._remember_expanded_window = lambda: None
    control = panel.messages_list = _Control(panel)
    control.texts = [_text(panel, m) for m in resident]
    control.focus = 60

    def sync(old, new, *, older_page=False, quiet=False):
        added = len(new) - len(old)
        control.texts[:0] = [_text(panel, m) for m in new[:added]]          # rows added above
        control.focus += added                                              # the control follows its row
    panel._sync_message_rows = sync
    return panel


IDLE, PREPEND = [], []


@pytest.fixture(autouse=True)
def _loops(monkeypatch):
    IDLE.clear()
    PREPEND.clear()
    monkeypatch.setattr(ss, "run_when_idle", IDLE.append)
    monkeypatch.setattr(ps, "next_step_size", lambda size, elapsed, target=0: size)
    monkeypatch.setattr(ps, "announce_row_focus", lambda lst, index: None)
    now = [0.0]

    def tick():
        now[0] += 0.001
        return now[0]
    monkeypatch.setattr(ss, "_clock", tick)


def _run_in_some_order(seed):
    rng = random.Random(seed)
    while IDLE or PREPEND:
        queue = rng.choice([q for q in (IDLE, PREPEND) if q])
        queue.pop(0)()


def _check(panel, focused_id):
    control, rows = panel.messages_list, panel._sorted_messages
    assert control.GetItemCount() == len(rows)
    wrong = [i for i, m in enumerate(rows) if control.texts[i] != _text(panel, m)]
    assert not wrong, f"{len(wrong)} rows with the text of another message, first at {wrong[:3]}"
    assert rows[control.focus]["key"]["id"] == focused_id           # the user is on the same message


def _older():
    return [_msg(f"o{i:03d}") for i in range(OLDER)]


@pytest.mark.parametrize("seed", range(12))
def test_a_regional_change_while_older_messages_are_added(seed):
    panel = _panel()
    focused = panel._sorted_messages[panel.messages_list.focus]["key"]["id"]
    ps.run_prepend_steps(panel, _older(), size=40, schedule=PREPEND.append)
    panel.date = "04/03"
    panel._pending_status_repaints |= {m["key"]["id"] for m in panel._sorted_messages}
    ListRefreshMixin._flush_status_repaints(panel)
    _run_in_some_order(seed)
    assert len(panel._sorted_messages) == RESIDENT + OLDER
    _check(panel, focused)


@pytest.mark.parametrize("seed", range(12))
def test_a_mass_selection_a_regional_change_and_older_messages_together(seed):
    panel = _panel()
    focused = panel._sorted_messages[panel.messages_list.focus]["key"]["id"]
    ps.run_prepend_steps(panel, _older(), size=40, schedule=PREPEND.append)
    chosen = {m["key"]["id"] for m in panel._sorted_messages[::2]}
    panel.selected |= chosen
    ss.write_row_markers(panel, chosen, schedule=IDLE.append)
    panel.date = "04/03"
    panel._pending_status_repaints |= {m["key"]["id"] for m in panel._sorted_messages}
    ListRefreshMixin._flush_status_repaints(panel)
    _run_in_some_order(seed)
    _check(panel, focused)
    assert sum(1 for t in panel.messages_list.texts if t.endswith("selected")) == len(chosen)


@pytest.mark.parametrize("seed", range(12))
def test_a_voice_sequence_a_selection_a_regional_change_and_older_messages_together(seed):
    panel = _panel()
    guard = panel._chain_repaint_guard = ChainRepaintGuard()
    guard.arm()
    guard.focus_moved_off("r059")                                    # the sequence just left this one
    focused = panel._sorted_messages[panel.messages_list.focus]["key"]["id"]     # r060 has focus
    ps.run_prepend_steps(panel, _older(), size=40, schedule=PREPEND.append)
    chosen = {m["key"]["id"] for m in panel._sorted_messages[1::3]} | {focused, "r059"}
    panel.selected |= chosen
    ss.write_row_markers(panel, chosen, schedule=IDLE.append)
    panel.date = "04/03"
    panel._pending_status_repaints |= {m["key"]["id"] for m in panel._sorted_messages}
    ListRefreshMixin._flush_status_repaints(panel)
    # the sequence moves on after the repaint began: the user's row is now another one, which
    # only the check made at the time of writing can still hold back
    later = "r080"
    panel.messages_list.focus = [m["key"]["id"] for m in panel._sorted_messages].index(later)
    _run_in_some_order(seed)
    control, rows = panel.messages_list, panel._sorted_messages
    index = {m["key"]["id"]: i for i, m in enumerate(rows)}
    focused = later
    # the parked rows were not written while the sequence ran...
    for mid in (focused, "r059", "r060"):
        # (the marker of a selection is written as it always was; the new date is not)
        assert control.texts[index[mid]].startswith(f"{mid} 03/04"), f"{mid} was repainted during the sequence"
        assert mid in guard.parked
    assert rows[control.focus]["key"]["id"] == focused
    # ...every other row is right...
    others = [i for i, m in enumerate(rows) if m["key"]["id"] not in (focused, "r059", "r060")]
    assert all(control.texts[i] == _text(panel, rows[i]) for i in others)
    # ...and the sequence ending hands them back, written once with the final state
    guard.release()
    panel._pending_status_repaints |= {focused, "r059", "r060"}
    ListRefreshMixin._flush_status_repaints(panel)
    _run_in_some_order(seed)
    _check(panel, focused)


def test_a_row_that_cannot_be_rendered_does_not_repeat_forever_while_pages_arrive():
    panel = _panel()
    good = panel._render_message_line

    def broken(msg, index=None, total=None):
        if msg["key"]["id"] == "r010":
            raise ValueError("odd")
        return good(msg, index, total)
    panel._render_message_line = broken
    ps.run_prepend_steps(panel, _older(), size=40, schedule=PREPEND.append)
    panel.date = "04/03"
    panel._pending_status_repaints |= {m["key"]["id"] for m in panel._sorted_messages}
    ListRefreshMixin._flush_status_repaints(panel)
    for _ in range(5000):
        if not (IDLE or PREPEND):
            break
        (IDLE or PREPEND).pop(0)()
    assert not IDLE and not PREPEND
