"""The drawn lists and bubbles on real native controls, inside a frame the
desktop never sees: the controls must stay exactly what a screen reader reads,
whatever is painted on them (client/ui/wa_views/rows.py and messages.py)."""
import sys
from types import SimpleNamespace

import pytest

from tests.conftest import hidden_frame

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the layout is Windows only")

wx = pytest.importorskip("wx")

from ui.accessible import CompatListBoxMessagesCtrl  # noqa: E402
from ui.wa_views import messages, rows  # noqa: E402
from ui.wa_views.bubble_layout import Content  # noqa: E402
from ui.wa_views.row_data import Row  # noqa: E402

WM_PAINT = 0x000F


@pytest.fixture
def frame(wx_app, monkeypatch):
    # The deferred calls run when a test says so (run_later()).
    later = []
    monkeypatch.setattr(wx, "CallAfter", lambda function, *args: later.append((function, args)))
    made = hidden_frame(size=(500, 400))
    made.later = later
    yield made
    made.Destroy()


def run_later(frame):
    for _ in range(20):
        if not frame.later:
            return
        waiting, frame.later[:] = list(frame.later), []
        for function, args in waiting:
            function(*args)
    raise AssertionError("it never settles")


def native_list(frame, texts):
    lst = wx.ListCtrl(frame, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.LC_NO_HEADER, size=(400, 300))
    lst.InsertColumn(0, "Conversations", width=380)
    for text in texts:
        lst.Append((text,))
    return lst


def send_paint(control):
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW(control.GetHandle(), WM_PAINT, 0, 0)


def picture_of(view, size=(400, 300)):
    bitmap = wx.Bitmap(*size)
    dc = wx.MemoryDC(bitmap)
    view.paint(dc)
    dc.SelectObject(wx.NullBitmap)
    return bitmap.ConvertToImage()


class Source:
    def __call__(self, index, text):
        return Row(title=text, subtitle="second line")

    def forget(self):
        pass


# ── The lists ────────────────────────────────────────────────────────────────

@pytest.fixture
def window():
    return SimpleNamespace(settings={})


def test_the_native_rows_are_as_tall_as_the_drawn_ones(frame, window):
    lst = native_list(frame, ["Ana", "Bo", "Cy"])
    painter = rows.RowsPainter(lst, window, Source())
    height = painter.wanted_height()
    assert abs(lst.GetItemRect(0).height - height) <= 1
    assert lst.GetItemRect(1).y - lst.GetItemRect(0).y == lst.GetItemRect(0).height
    window.settings = {"user_interface": {"font_scale_percent": 200}}
    painter.apply()
    assert lst.GetItemRect(0).height > height


def test_the_list_keeps_its_rows_focus_and_text(frame, window):
    lst = native_list(frame, ["Ana 2 unread", "Bo"])
    lst.Focus(1)
    lst.Select(1)
    painter = rows.RowsPainter(lst, window, Source())
    painter.apply()
    assert [lst.GetItemText(i) for i in range(2)] == ["Ana 2 unread", "Bo"]
    assert lst.GetFocusedItem() == lst.GetFirstSelected() == 1
    assert lst.GetItemCount() == 2 and lst.GetColumnCount() == 1


def test_the_native_list_is_painted_by_the_painter(frame, window, monkeypatch):
    lst = native_list(frame, ["Ana"])
    painter = rows.RowsPainter(lst, window, Source())
    painted = []
    monkeypatch.setattr(painter, "paint", painted.append)
    send_paint(lst)
    assert len(painted) == 1


def test_a_painter_that_fails_gives_the_list_back_to_windows(frame, window, monkeypatch):
    lst = native_list(frame, ["Ana"])
    painter = rows.RowsPainter(lst, window, Source())
    calls = []

    def broken(_dc):
        calls.append(1)
        raise ValueError("x")
    monkeypatch.setattr(painter, "paint", broken)
    send_paint(lst)
    send_paint(lst)
    assert calls == [1] and lst.GetItemText(0) == "Ana"


def test_every_row_on_screen_is_drawn_where_windows_has_it(frame, window, monkeypatch):
    lst = native_list(frame, [f"chat {n}" for n in range(50)])
    painter = rows.RowsPainter(lst, window, Source())
    lst.EnsureVisible(30)
    drawn = {}
    monkeypatch.setattr(rows, "draw_row", lambda pen, fonts, mw, row, rect, c, **k: drawn.update({row.title: rect.y}))
    picture_of(painter)
    assert drawn["chat 30"] == lst.GetItemRect(30).y
    assert "chat 0" not in drawn and len(drawn) < 12


def test_a_drawn_row_leaves_ink(frame, window):
    lst = native_list(frame, ["Ana"])
    image = picture_of(rows.RowsPainter(lst, window, Source()))
    colours = {(image.GetRed(x, y), image.GetGreen(x, y), image.GetBlue(x, y))
               for x in range(0, 200, 2) for y in range(0, 60, 2)}
    assert len(colours) > 3


class NavPanel:
    def __init__(self, frame, window):
        self.main_window = window
        self._nav_keys = ["conversations", "archived", "status", "settings"]
        self.nav_list = native_list(frame, ["Conversations alt+1", "Archived", "Status", "Settings"])
        self.opened = []

    def on_nav_item_selected(self, event):
        self.opened.append(event.GetIndex())


def test_the_rail_opens_an_entry_on_a_click_that_ends_on_it(frame, window, monkeypatch):
    window.get_archived_unread_count = lambda: 4
    nav = NavPanel(frame, window)
    painter = rows.NavPainter(nav)
    picture_of(painter)
    where = [wx.Point(20, nav.nav_list.GetItemRect(1).y + 5)]
    monkeypatch.setattr(wx, "GetMousePosition", lambda: nav.nav_list.ClientToScreen(where[0]))
    painter._clicked(1)
    assert nav.opened == [1]
    where[0] = wx.Point(20, nav.nav_list.GetItemRect(3).y + 5)      # let go somewhere else
    painter._clicked(1)
    assert nav.opened == [1]
    assert nav.nav_list.GetItemText(1) == "Archived"


def test_the_rail_follows_a_panel_opened_with_the_keyboard(frame, window, monkeypatch):
    window.get_archived_unread_count = lambda: 0
    window.calls_panel = wx.Panel(frame)
    window.calls_panel.Hide()
    nav = NavPanel(frame, window)
    painter = rows.NavPainter(nav)
    drawn = []
    monkeypatch.setattr(nav.nav_list, "Refresh", lambda *args: drawn.append(painter._active()))
    window.calls_panel.Show()
    window.calls_panel.Hide()
    assert "calls" in drawn and drawn[-1] == "conversations"


def test_the_selected_row_is_not_marked_by_its_fill_alone(frame, window):
    lst = native_list(frame, ["Ana", "Bela"])
    lst.Select(0)
    image = picture_of(rows.RowsPainter(lst, window, Source()))
    first, second = (lst.GetItemRect(index) for index in (0, 1))
    def at(rect, x):
        y = rect.y + rect.height // 2
        return image.GetRed(x, y), image.GetGreen(x, y), image.GetBlue(x, y)
    assert at(first, first.x + 1) != at(first, first.x + 8)
    assert at(second, second.x + 1) == at(second, second.x + 8)


def test_pointing_at_an_entry_says_its_name(frame, window):
    nav = NavPanel(frame, window)
    window.get_archived_unread_count = lambda: 0
    painter = rows.NavPainter(nav)
    painter._point_at(2)
    assert nav.nav_list.GetToolTipText() == "Status"
    painter._point_at(-1)
    assert not nav.nav_list.GetToolTipText()


# ── The bubbles ──────────────────────────────────────────────────────────────

class Panel:
    """What the bubbles read of ConversationsPanel."""

    def __init__(self, window, bodies):
        self.main_window = window
        self._sorted_messages = [{"key": {"id": str(n)}, "body": body} for n, body in enumerate(bodies)]
        self.messages_list = None


@pytest.fixture(params=["classic", "listbox"])
def conversation(request, frame, window, monkeypatch):
    monkeypatch.setattr(messages, "row_content", lambda panel, index, text: Content(
        "in", body=panel._sorted_messages[index]["body"], meta="20:13"))
    panel = Panel(window, [f"message {n}" for n in range(40)])
    if request.param == "classic":
        lst = wx.ListCtrl(frame, style=wx.LC_REPORT | wx.LC_SINGLE_SEL, size=(400, 300))
        lst.InsertColumn(0, "Messages", width=380)
    else:
        lst = CompatListBoxMessagesCtrl(frame)
        lst.SetSize((400, 300))
    panel.messages_list = lst
    for message in panel._sorted_messages:
        lst.Append((message["body"],))
    panel.view = messages.MessageView(panel, lst)
    run_later(frame)
    return panel


def on_screen(view):
    return [index for index, _y, _h in view.scroller.rows()]


def add_message(panel, frame, body="new"):
    panel._sorted_messages.append({"key": {"id": body}, "body": body})
    panel.messages_list.Append((body,))
    run_later(frame)


def test_the_view_covers_the_list_and_starts_at_the_end(conversation, frame):
    view, lst = conversation.view, conversation.messages_list
    assert view.GetRect() == lst.GetRect() and view.IsShown()
    assert on_screen(view)[-1] == 39
    assert not view.AcceptsFocus() and not view.CanAcceptFocus()
    picture_of(view)
    lst.Hide()
    view.place()
    assert not view.IsShown()


def test_rows_added_and_removed_are_followed(conversation, frame):
    view = conversation.view
    add_message(conversation, frame)
    assert view.scroller.count == 41 and on_screen(view)[-1] == 40
    conversation._sorted_messages.pop()
    conversation.messages_list.DeleteItem(40)
    run_later(frame)
    assert view.scroller.count == 40 and on_screen(view)[-1] == 39
    conversation._sorted_messages.clear()
    conversation.messages_list.DeleteAllItems()
    run_later(frame)
    assert view.scroller.count == 0 and on_screen(view) == []


def test_reading_further_up_is_not_disturbed(conversation, frame):
    view = conversation.view
    view._scroll(-400)
    before = view.scroller.rows()
    add_message(conversation, frame)
    conversation.messages_list.SetItemText(39, "message 39, read")
    run_later(frame)
    assert view.scroller.rows() == before


def test_moving_the_focus_brings_the_message_into_view(conversation, frame):
    view, lst = conversation.view, conversation.messages_list
    lst.Focus(3)
    lst.Select(3)
    view.refresh_soon()
    run_later(frame)
    assert 3 in on_screen(view)


def test_a_change_the_native_text_does_not_have_is_drawn(conversation, frame):
    view = conversation.view
    height = view._height_of(39)
    conversation._sorted_messages[39]["body"] = "word " * 200
    conversation.messages_list.RefreshItem(39)
    run_later(frame)
    assert view._height_of(39) > height


def test_nothing_is_laid_out_again_when_nothing_changed(conversation, frame, monkeypatch):
    def again(*_args):
        raise AssertionError("laid out again")
    monkeypatch.setattr(messages, "layout_bubble", again)
    conversation.view.refresh_soon()
    run_later(frame)
    picture_of(conversation.view)


def test_only_the_rows_on_screen_are_read(conversation, frame, monkeypatch):
    read = []
    original = messages.row_content
    monkeypatch.setattr(messages, "row_content", lambda panel, index, text: read.append(index) or original(
        panel, index, text))
    conversation.view.refresh_soon()
    run_later(frame)
    assert read and min(read) >= min(on_screen(conversation.view))


def test_a_click_focuses_the_message_under_it(conversation, frame):
    view, lst = conversation.view, conversation.messages_list
    heard = []
    lst.Bind(wx.EVT_LIST_ITEM_SELECTED, lambda event: heard.append(event.GetIndex()))
    index, y, height = view.scroller.rows()[1]
    assert view._focus_row(y + height // 2) == index
    assert lst.GetFocusedItem() == index and heard[-1] == index


def test_the_menu_is_for_the_message_clicked_when_older_ones_load(conversation, frame):
    """The focus on the first message loads the page before it."""
    view, lst = conversation.view, conversation.messages_list
    lst.Focus(0)
    lst.Select(0)
    view.refresh_soon()
    run_later(frame)
    lst.Focus(5)
    lst.Select(5)
    loaded = []

    def load(event):
        event.Skip()
        row = event.GetIndex() if isinstance(lst, wx.ListCtrl) else event.GetInt()
        if row == 0 and not loaded:
            loaded.append(1)
            for number in range(3):
                conversation._sorted_messages.insert(number, {"key": {"id": f"old{number}"}, "body": f"old {number}"})
                lst.InsertItem(number, f"old {number}")
    lst.Bind(wx.EVT_LIST_ITEM_FOCUSED if isinstance(lst, wx.ListCtrl) else wx.EVT_LISTBOX, load)
    index = view._focus_row(view.scroller.rows()[0][1] + 5)
    assert loaded and index == 3 and conversation._sorted_messages[index]["body"] == "message 0"
    chosen = lst.GetFirstSelected() if isinstance(lst, wx.ListCtrl) else lst.GetSelection()
    assert chosen == 3


def test_a_very_long_message_only_draws_what_is_on_screen(conversation, frame, monkeypatch):
    view = conversation.view
    conversation._sorted_messages[39]["body"] = "line\n" * 5000
    conversation.messages_list.RefreshItem(39)
    run_later(frame)
    written = []
    monkeypatch.setattr(messages.drawing.Pen, "text", lambda self, text, *args: written.append(text))
    picture_of(view)
    assert 0 < len(written) < 100


def test_new_messages_do_not_push_out_the_one_being_read(conversation, frame, monkeypatch):
    view, lst = conversation.view, conversation.messages_list
    monkeypatch.setattr(lst, "HasFocus", lambda: True)
    lst.Focus(37)
    lst.Select(37)
    view.refresh_soon()
    run_later(frame)
    for number in range(20):
        add_message(conversation, frame, f"new {number}")
    assert 37 in on_screen(view)
    monkeypatch.setattr(lst, "HasFocus", lambda: False)
    view.scroller.to_bottom()
    view._scroll(0)
    add_message(conversation, frame, "last")
    assert on_screen(view)[-1] == 60            # typing an answer: the end is followed


def test_a_double_click_opens_the_message(conversation, frame):
    view, lst = conversation.view, conversation.messages_list
    opened = []
    lst.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda event: opened.append(event.GetIndex()))
    index, y, height = view.scroller.rows()[1]
    view._on_double(SimpleNamespace(GetPosition=lambda: wx.Point(50, y + height // 2)))
    assert opened == [index]


def test_a_new_font_size_makes_the_bubbles_larger(conversation, frame):
    view = conversation.view
    height = view._height_of(39)
    conversation.main_window.settings = {"user_interface": {"font_scale_percent": 200}}
    view.apply()
    run_later(frame)
    assert view._height_of(39) > height


def _key(code, modifiers=wx.MOD_CONTROL):
    skipped = []
    return SimpleNamespace(GetKeyCode=lambda: code, GetModifiers=lambda: modifiers,
                           Skip=lambda: skipped.append(1), skipped=skipped)


def test_ctrl_down_reads_on_in_a_message_taller_than_the_list(conversation, frame):
    view, lst = conversation.view, conversation.messages_list
    event = _key(wx.WXK_DOWN)
    lst.Focus(39)
    lst.Select(39)
    view._on_list_key(event)
    assert event.skipped                        # a message that fits: the list's own key
    conversation._sorted_messages[20]["body"] = "line\n" * 80
    lst.Focus(20)
    lst.Select(20)
    view.refresh_soon()
    run_later(frame)
    assert view.scroller.rows()[0][:2] == (20, 0)
    event = _key(wx.WXK_DOWN)
    view._on_list_key(event)
    assert not event.skipped and view.scroller.rows()[0][1] < 0
    plain = _key(wx.WXK_DOWN, wx.MOD_NONE)
    view._on_list_key(plain)
    assert plain.skipped


def test_pointing_at_a_bubble_gives_the_mouse_reader_its_text(conversation, frame):
    view = conversation.view
    index, y, height = view.scroller.rows()[1]
    view._on_motion(SimpleNamespace(Skip=lambda: None, GetPosition=lambda: wx.Point(50, y + height // 2)))
    assert view.GetLabel() == f"message {index}"


def test_the_mouse_reader_never_gets_text_that_is_gone(conversation, frame):
    view, lst = conversation.view, conversation.messages_list
    where = SimpleNamespace(Skip=lambda: None, GetPosition=lambda: wx.Point(50, view.scroller.rows()[1][1] + 5))
    view._on_motion(where)
    assert view.GetLabel()
    view._on_leave(where)
    assert view.GetLabel() == ""
    view._on_motion(where)
    conversation._sorted_messages[:] = [{"key": {"id": f"b{n}"}, "body": f"other {n}"} for n in range(40)]
    lst.DeleteAllItems()
    assert view.GetLabel() == ""                # at once: the chat may be a locked one
    for message in conversation._sorted_messages:
        lst.Append((message["body"],))
    run_later(frame)
    assert view.GetLabel().startswith("other ")  # the mouse has not moved
    lst.Hide()
    view.place()
    assert view.GetLabel() == ""


def test_bubbles_that_cannot_be_drawn_uncover_the_list(conversation, frame, monkeypatch):
    def broken(_dc):
        raise ValueError("x")
    monkeypatch.setattr(conversation.view, "paint", broken)
    send_paint(conversation.view)
    run_later(frame)
    assert not conversation.view.IsShown() and conversation.messages_list.IsShown()


# ── Installing ───────────────────────────────────────────────────────────────

def test_one_part_that_fails_leaves_the_others(frame, monkeypatch):
    from ui import wa_views
    made = []

    class Painter:
        def __init__(self, lst, *_rest):
            made.append(lst)
            if lst == "broken":
                raise ValueError("x")

        def apply(self):
            made.append("apply")
    monkeypatch.setattr(rows, "RowsPainter", Painter)
    panel = SimpleNamespace(conversations_list="chats")
    archived = SimpleNamespace(conversations_list="broken")
    window = SimpleNamespace(conversations_panel=panel, archived_conversations_panel=archived)
    wa_views.install(window)
    wa_views.install(window)
    assert made == ["chats", "broken", "apply"]         # one try each, then kept up to date
