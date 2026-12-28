"""The status bar stays along the bottom edge of the window.

NVDA+End finds the bar by asking Windows for the object under the window's
bottom-left corner; a bar left where it was before a resize is read as another
control. A real frame (off screen, see conftest.hidden_frame) shows that wx
leaves the bar behind when the frame is resized without being on screen."""
import sys
from types import SimpleNamespace

import pytest

from core import status_bar as sb
from main_window.status_bar import StatusBarMixin


def test_the_bar_belongs_along_the_bottom_edge_across_the_width():
    assert sb.bar_rect_at_bottom(800, 600, 23) == (0, 577, 800, 23)


def test_a_window_shorter_than_the_bar_gets_a_bar_that_fits():
    assert sb.bar_rect_at_bottom(100, 10, 23) == (0, 0, 100, 10)
    assert sb.bar_rect_at_bottom(-5, -5, 23) == (0, 0, 0, 0)


def test_misplaced_compares_the_whole_rectangle():
    assert not sb.is_misplaced((0, 577, 800, 23), (0, 577, 800, 23))
    assert sb.is_misplaced((0, 538, 884, 23), (0, 577, 800, 23))


def test_a_burst_of_events_queues_one_check(monkeypatch):
    import main_window.status_bar as module
    queued = []
    monkeypatch.setattr(module.wx, "CallAfter", lambda fn, *a: queued.append(fn))
    window = SimpleNamespace(_status_bar_fix_queued=False,
                             keep_status_bar_at_bottom=lambda: None)
    for _ in range(5):
        StatusBarMixin.queue_status_bar_placement(window)
    assert len(queued) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="the guard is for the Windows bar")
def test_a_bar_left_behind_by_a_resize_is_put_back():
    import wx
    from tests.conftest import hidden_frame
    app = wx.GetApp() or wx.App(False)
    frame = hidden_frame(size=(900, 600))
    try:
        panel = wx.Panel(frame)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(panel, 1, wx.EXPAND)
        frame.SetSizer(sizer)
        bar = wx.StatusBar(frame, name="WinZapp")
        frame.SetStatusBar(bar)
        for size in ((400, 300), (1200, 800)):
            frame.SetSize(size)
            app.ProcessPendingEvents()
            holder = SimpleNamespace(status_bar=bar, _status_bar_fix_queued=True,
                                     GetHandle=frame.GetHandle, IsIconized=frame.IsIconized)
            # wx's own client size leaves the bar out, so its top edge is that height
            stale = tuple(bar.GetRect())
            assert stale[1] != frame.GetClientSize().height, \
                "wx already placed the bar: the guard would be dead code"
            StatusBarMixin.keep_status_bar_at_bottom(holder)
            x, y, w, h = bar.GetRect()
            client = frame.GetClientSize()
            assert (x, w, y) == (0, client.width, client.height)
            assert holder._status_bar_fix_queued is False
    finally:
        frame.Destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="the guard is for the Windows bar")
def test_a_hundred_resizes_cost_one_check_and_no_resize_loop(monkeypatch):
    """Measured on a real, never shown frame: 100 size changes queue one check;
    the correction moves the bar once, raises no size event of the frame, and a
    second check finds nothing to do."""
    import wx
    import main_window.status_bar as module
    from tests.conftest import hidden_frame
    app = wx.GetApp() or wx.App(False)  # noqa: F841 - keeps the app alive for the test
    frame = hidden_frame(size=(900, 600))
    try:
        panel = wx.Panel(frame)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(panel, 1, wx.EXPAND)
        frame.SetSizer(sizer)
        bar = wx.StatusBar(frame, name="WinZapp")
        frame.SetStatusBar(bar)
        queued, frame_sizes, bar_moves = [], [], []
        monkeypatch.setattr(module.wx, "CallAfter", lambda fn, *a: queued.append(fn))
        frame.Bind(wx.EVT_SIZE, lambda e: (frame_sizes.append(1), e.Skip()))
        holder = SimpleNamespace(status_bar=bar, _status_bar_fix_queued=False,
                                 GetHandle=frame.GetHandle, IsIconized=frame.IsIconized)
        holder.keep_status_bar_at_bottom = lambda: StatusBarMixin.keep_status_bar_at_bottom(holder)
        for i in range(100):
            frame.SetSize((400 + 7 * i, 300 + 5 * i))
            StatusBarMixin.queue_status_bar_placement(holder)
        assert len(queued) == 1
        sizes_before = len(frame_sizes)
        real_set_size = bar.SetSize
        bar.SetSize = lambda *a: (bar_moves.append(a), real_set_size(*a))[1]
        queued[0]()
        assert len(bar_moves) == 1
        assert len(frame_sizes) == sizes_before, "the correction raised a size event of the frame"
        StatusBarMixin.keep_status_bar_at_bottom(holder)
        assert len(bar_moves) == 1
        del bar.SetSize
    finally:
        frame.Destroy()
