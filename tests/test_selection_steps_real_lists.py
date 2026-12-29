"""Row markers on the real list controls, driven by the real idle event.

The steps run when the message loop is idle (selection_steps.run_when_idle).
Here the idle events are sent by hand, a key press is a call that changes
the selection and asks for the rows again, and what is checked at the end is
what every row of the real control shows."""

import pytest
import wx

from tests.conftest import hidden_frame
from ui.accessible import CompatListBoxMessagesCtrl
from ui.conversation_panel import selection_steps as ss

ROWS = 700          # above SMALL_SELECTION_ROWS and FIRST_STEP_ROWS, still quick


class _Panel:
    def __init__(self, lst, n):
        self.messages_list = lst
        self.selected_messages = set()
        self._selection_paint = None
        self._sorted_messages = [{"key": {"id": f"m{i}"}} for i in range(n)]
        self._sorted_messages.insert(2, {"_type": "unread_separator"})
        for i in range(len(self._sorted_messages)):
            if isinstance(lst, wx.ListCtrl):
                lst.InsertItem(i, "-")
            else:
                lst.Append(("-",))
        total = len(self._sorted_messages)
        for i, row in enumerate(self._sorted_messages):
            if "key" in row:
                lst.SetItemText(i, self._render_message_line(row, i, total))

    def _render_message_line(self, msg, index, total):
        mid = msg["key"]["id"]
        return f"{mid}{' selected' if mid in self.selected_messages else ''}"

    def key(self, ids, add=True):
        """A key that changes the selection of *ids* and asks for their rows."""
        (self.selected_messages.update if add else self.selected_messages.difference_update)(ids)
        ss.write_row_markers(self, set(ids))

    def wrong_rows(self):
        lst = self.messages_list
        read = lst.GetItemText if isinstance(lst, wx.ListCtrl) else lst.GetString
        return [i for i, row in enumerate(self._sorted_messages)
                if "key" in row and read(i) != self._render_message_line(row, i, 0)]

    def all_ids(self):
        return {row["key"]["id"] for row in self._sorted_messages if "key" in row}


def _round(app) -> bool:
    """One idle round of the application: whether a step asked for another."""
    event = wx.IdleEvent()
    app.ProcessEvent(event)
    return event.MoreRequested()


def _idle(app, rounds=None):
    """Idle rounds until the steps have nothing left (or *rounds* of them)."""
    done = 0
    while ss._idle["queue"] and (rounds is None or done < rounds):
        _round(app)
        done += 1
        assert done < 10000, "the steps never end"


@pytest.fixture(params=["classic", "listbox"])
def panel(request, wx_app):
    frame = hidden_frame(size=(600, 400))
    if request.param == "classic":
        lst = wx.ListCtrl(frame, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        lst.InsertColumn(0, "Messages", width=360)
    else:
        lst = CompatListBoxMessagesCtrl(frame)
    p = _Panel(lst, ROWS)
    yield p
    _idle(wx_app)
    frame.Destroy()
    wx.Yield()
    ss._idle["queue"].clear()


def test_select_all_ends_with_every_row_marked(panel, wx_app):
    panel.key(panel.all_ids())
    assert ss._idle["queue"] and panel._selection_paint is not None   # not all at once
    _idle(wx_app)
    assert panel.wrong_rows() == [] and panel._selection_paint is None


def test_one_idle_round_runs_one_step_and_a_failing_step_does_not_stop_the_next(wx_app):
    ran = []
    ss.run_when_idle(lambda: 1 / 0)
    ss.run_when_idle(lambda: ran.append("second"))
    assert _round(wx_app) is True                # one step run, more asked for
    assert ran == []
    assert _round(wx_app) is False
    assert ran == ["second"] and not ss._idle["queue"]


def test_toggling_select_all_many_times_fast_ends_exact(panel, wx_app):
    everything = panel.all_ids()
    for n in range(9):                           # Ctrl+Shift+Space, nine times
        panel.key(everything, add=n % 2 == 0)
        _idle(wx_app, rounds=n % 3)              # the loop runs a little between presses
    _idle(wx_app)
    assert panel.wrong_rows() == []
    assert panel.selected_messages == everything


def test_ctrl_space_then_escape_in_the_middle_of_the_steps(panel, wx_app):
    panel.key(panel.all_ids())
    _idle(wx_app, rounds=1)
    panel.key(set(panel.selected_messages), add=False)      # Escape
    _idle(wx_app)
    assert panel.wrong_rows() == [] and not panel.selected_messages


def test_shift_home_then_shift_end_overlap_ends_exact(panel, wx_app):
    ids = [r["key"]["id"] for r in panel._sorted_messages if "key" in r]
    panel.key(ids[:400])                                     # Shift+Home from row 400
    _idle(wx_app, rounds=1)
    panel.key(ids[300:])                                     # Shift+End from row 300
    _idle(wx_app)
    assert panel.wrong_rows() == [] and panel.selected_messages == set(ids)


def test_shift_down_while_a_chain_is_running_joins_it(panel, wx_app):
    panel.key({f"m{i}" for i in range(500)})
    panel.key({"m600"})
    panel.key({"m601"})
    _idle(wx_app)
    assert panel.wrong_rows() == [] and len(panel.selected_messages) == 502


def test_a_mass_flag_repaint_during_an_unfinished_refresh(panel, wx_app):
    panel.key(panel.all_ids())
    _idle(wx_app, rounds=2)
    found = ss.repaint_rows(panel, {f"m{i}" for i in range(300)})    # star: rows owed again
    assert len(found) == 300
    _idle(wx_app)
    assert panel.wrong_rows() == []


def test_another_conversation_ends_the_chain_and_leaves_nothing_pending(panel, wx_app):
    panel.key(panel.all_ids())
    panel._sorted_messages = list(panel._sorted_messages)     # the list was rebuilt
    _idle(wx_app)
    assert panel._selection_paint is None and not ss._idle["queue"]


def test_a_destroyed_panel_ends_the_chain_and_leaves_nothing_pending(wx_app):
    frame = hidden_frame(size=(600, 400))
    lst = CompatListBoxMessagesCtrl(frame)
    p = _Panel(lst, ROWS)
    p.key(p.all_ids())
    frame.Destroy()
    wx.Yield()
    _idle(wx_app)
    assert p._selection_paint is None and not ss._idle["queue"]
