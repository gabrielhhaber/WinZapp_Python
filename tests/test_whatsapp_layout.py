"""The arrangement of the WhatsApp-style layout (client/ui/whatsapp_layout.py)
and its chat header, on real controls inside a frame the desktop never sees."""
import sys
from types import SimpleNamespace

import pytest

from tests.conftest import hidden_frame

wx = pytest.importorskip("wx")

from ui import theme, wa_views, whatsapp_layout as layout  # noqa: E402
from ui.wa_views.chat_header import ChatHeader, header_texts  # noqa: E402

COMPOSER = [("message_label", False), ("message_field", False), ("_remove_quote_btn", True),
            ("_emoji_btn", True), ("_writing_help_btn", True), ("_pending_mentions_panel", False),
            ("send_message_btn", True), ("_add_attachment_btn", True),
            ("record_voice_message_btn", True), ("_record_voice_system_btn", True), ("_voice_panel", False)]
CONVERSATION = [("_conv_data_btn", False), ("_group_call_unavailable_btn", False), ("_video_call_btn", True),
                ("_voice_call_btn", True), ("_group_call_join_btn", True), ("_pinned_messages_btn", True),
                ("_search_open_btn", True), ("_search_panel", False), ("messages", False),
                ("_return_call_btn", True), ("_read_more_btn", True)] + COMPOSER


# ── The plan, without wx ─────────────────────────────────────────────────────

def _named(rows, items):
    return [(kind, [items[index][0] for index in row]) for kind, row in rows]


def test_the_plan_of_a_conversation():
    assert _named(layout.plan_conversation(CONVERSATION), CONVERSATION) == [
        ("header", ["_conv_data_btn", "_video_call_btn", "_voice_call_btn",
                    "_pinned_messages_btn", "_search_open_btn"]),
        ("one", ["_group_call_unavailable_btn"]),
        ("buttons", ["_group_call_join_btn"]),
        ("one", ["_search_panel"]),
        ("one", ["messages"]),
        ("buttons", ["_return_call_btn", "_read_more_btn"]),
        ("one", ["message_label"]),
        ("composer", ["_emoji_btn", "_add_attachment_btn", "message_field", "send_message_btn",
                      "record_voice_message_btn", "_record_voice_system_btn"]),
        ("buttons", ["_remove_quote_btn", "_writing_help_btn"]),
        ("one", ["_pending_mentions_panel"]),
        ("one", ["_voice_panel"]),
    ]


def test_a_field_that_wraps_keeps_a_row_of_its_own():
    rows = _named(layout.plan_conversation(COMPOSER, wraps=True), COMPOSER)
    assert rows[1:3] == [("one", ["message_field"]), ("buttons", [
        "_emoji_btn", "_add_attachment_btn", "send_message_btn",
        "record_voice_message_btn", "_record_voice_system_btn"])]


@pytest.mark.parametrize("wraps", [False, True])
@pytest.mark.parametrize("items", [CONVERSATION, COMPOSER, [], [("", True), ("", False), ("", True)],
                                   [item for item in CONVERSATION if item[0] != "message_field"],
                                   [item for item in CONVERSATION if item[0] != "_conv_data_btn"]])
def test_every_control_is_placed_once(items, wraps):
    placed = [index for _kind, row in layout.plan_conversation(items, wraps) for index in row]
    assert sorted(placed) == list(range(len(items)))


def test_the_column_leaves_room_for_the_chat():
    assert layout.column_width(1900, 100, 4) == 400
    assert layout.column_width(1900, 200, 4) == 600
    assert layout.column_width(900, 200, 4) == 342
    assert layout.column_width(300, 100, 4) == 240


def test_the_column_makes_room_for_long_filters():
    assert layout.column_width(1300, 100, 4, 420) == 420
    assert layout.column_width(1300, 100, 4, 300) == layout.column_width(1300, 100, 4)
    assert layout.column_width(1000, 100, 4, 900) == 450


def test_icons_go_below_only_when_the_field_has_no_room():
    assert layout.icons_fit(400, 4, 40, 4)
    assert not layout.icons_fit(400, 4, 60, 4)


def test_icons_grow_with_the_font_up_to_a_point():
    assert [layout.grown(40, percent) for percent in (80, 100, 125, 150, 300)] == [40, 40, 50, 60, 60]


def test_header_texts():
    assert header_texts("Book club", "Book club, 5 participants", "Group info") == ("Book club", "5 participants")
    assert header_texts("Ana", "Ana", "Contact info") == ("Ana", "Contact info")
    assert header_texts("Ana", "Anabela, online", "") == ("Ana", "Anabela, online")
    assert header_texts("", "", "Group info") == ("Group info", "")
    assert header_texts("Bo", None, None) == ("Bo", "")


# ── On real controls ─────────────────────────────────────────────────────────

needs_windows = pytest.mark.skipif(sys.platform != "win32", reason="the layout is Windows only")

HIDDEN = ("_group_call_unavailable_btn", "_search_panel", "_remove_quote_btn", "send_message_btn",
          "_pending_mentions_panel", "_voice_panel", "_return_call_btn", "_read_more_btn", "_group_call_join_btn")


def _list(parent, sizer):
    lst = wx.ListCtrl(parent, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
    lst.InsertColumn(0, "List", width=200)
    sizer.Add(lst, 1, wx.EXPAND | wx.ALL, 5)
    return lst


def _radio(parent, sizer):
    radio = wx.RadioBox(parent, label="Filter", choices=["All", "Unread"], majorDimension=1,
                        style=wx.RA_SPECIFY_ROWS)
    sizer.Add(radio, 0, wx.EXPAND)
    return radio


def _chats(window, parent, wraps, visible):
    panel = wx.Panel(parent)
    panel.main_window = window
    panel.conversation, panel.conversation_name = {"remoteJid": "5511900000001@s.whatsapp.net"}, "Ana"
    panel._pinned_messages, panel._pinned_snapshot_known = [1, 2], True
    outer = wx.BoxSizer(wx.VERTICAL)
    panel.search_label = wx.StaticText(panel, label="&Search chats")
    panel.search_field = wx.TextCtrl(panel, style=wx.TE_DONTWRAP)
    panel._new_conv_btn = wx.Button(panel, label="New chat")
    panel._wa_list_label = wx.StaticText(panel, label="List")
    panel._wa_list_reload = wx.Button(panel, label="Reload")
    panel._wa_list_manage = wx.Button(panel, label="Manage")
    for part in (panel.search_label, panel.search_field, panel._new_conv_btn, panel._wa_list_label,
                 panel._wa_list_reload, panel._wa_list_manage):
        outer.Add(part, 0, wx.EXPAND if part is panel.search_field else 0, 5)
    panel._filter_radio = _radio(panel, outer)
    panel.conversations_label = wx.StaticText(panel, label="Chats")
    outer.Add(panel.conversations_label, 0, wx.LEFT, 5)
    panel.conversations_list = _list(panel, outer)

    inner = panel.conversation_panel = wx.Panel(panel)
    sizer = wx.BoxSizer(wx.VERTICAL)
    for name, button in CONVERSATION:
        if name == "messages":
            panel.messages_label = wx.StaticText(inner, label="Messages")
            sizer.Add(panel.messages_label, 0, wx.LEFT, 5)
            panel.messages_list = _list(inner, sizer)
            panel._message_list_controls = {"classic": panel.messages_list}
            continue
        if name == "message_field":
            control = wx.TextCtrl(inner, style=wx.TE_MULTILINE | (0 if wraps else wx.TE_DONTWRAP))
        elif name.endswith("_btn") and not button or name == "_conv_data_btn":
            from wx.adv import CommandLinkButton
            control = CommandLinkButton(inner, mainLabel="Contact info", note="Ana, online")
        elif button:
            control = wx.Button(inner, label=name)
        elif name == "message_label":
            control = wx.StaticText(inner, label="Message")
        else:
            control = wx.Panel(inner)
        setattr(panel, name, control)
        if name == "message_field" and wraps:
            control.SetMinSize((300, -1))
            row = wx.BoxSizer(wx.HORIZONTAL)
            row.Add(control, 0, wx.EXPAND)
            sizer.Add(row, 0, wx.EXPAND | wx.ALL, 5)
        else:
            sizer.Add(control, 0, wx.EXPAND if name in ("message_field", "_conv_data_btn") else 0, 5)
        if name in HIDDEN and name not in visible:
            control.Hide()
    inner.SetSizer(sizer)
    outer.Add(inner, 1, wx.EXPAND | wx.ALL, 5)
    panel.SetSizer(outer)
    return panel


def _side(window, parent, heading, search=True):
    panel = wx.Panel(parent)
    panel.main_window = window
    sizer = wx.BoxSizer(wx.VERTICAL)
    caption = wx.StaticText(panel, label=heading)
    sizer.Add(caption, 0, wx.LEFT, 5)
    if search:
        panel._filter_radio = _radio(panel, sizer)
        panel.search_label = wx.StaticText(panel, label="Search " + heading)
        panel.search_field = wx.TextCtrl(panel, style=wx.TE_DONTWRAP)
        sizer.Add(panel.search_label, 0, wx.LEFT, 5)
        sizer.Add(panel.search_field, 0, wx.EXPAND | wx.LEFT, 5)
    panel.conversations_list = _list(panel, sizer)
    panel.SetSizer(sizer)
    panel.Hide()
    return panel, caption


def build_window(frame, wraps=False, visible=()):
    window = SimpleNamespace(settings={}, i18n=SimpleNamespace(t=lambda key: key), Layout=frame.Layout,
                             is_chat_locked=lambda jid: False)
    outside = wx.BoxSizer(wx.HORIZONTAL)
    nav = window.navigation_panel = wx.Panel(frame)
    sizer = wx.BoxSizer(wx.VERTICAL)
    nav.nav_label = wx.StaticText(nav, label="Navigation")
    sizer.Add(nav.nav_label, 0, wx.LEFT, 5)
    nav.nav_list = _list(nav, sizer)
    nav.SetSizer(sizer)
    outside.Add(nav, 0, wx.EXPAND | wx.ALL, 5)
    content = window.content_panel = wx.Panel(frame)
    outside.Add(content, 1, wx.EXPAND | wx.ALL, 5)
    around = wx.BoxSizer(wx.VERTICAL)
    archived, archived.conversations_label = _side(window, content, "archived")
    window.archived_conversations_panel = archived
    window.conversations_panel = _chats(window, content, wraps, visible)
    locked, locked.heading = _side(window, content, "locked")
    window.locked_conversations_panel = locked
    calls, caption = _side(window, content, "calls", search=False)
    window.calls_panel, calls._list_labels, calls._lists = calls, {"all": caption}, {"all": calls.conversations_list}
    status, status._list_label = _side(window, content, "status", search=False)
    window.status_panel, status._status_list = status, status.conversations_list
    status._viewer_panel = wx.Panel(status)
    status.GetSizer().Add(status._viewer_panel, 0, wx.EXPAND)
    for panel in (archived, window.conversations_panel, locked, calls, status):
        around.Add(panel, 1, wx.EXPAND)
    content.SetSizer(around)
    frame.SetSizer(outside)
    frame.Layout()
    return window


@pytest.fixture
def frame(wx_app, monkeypatch):
    monkeypatch.setattr(theme, "_painted", {})
    monkeypatch.setattr(theme, "_themed", {})
    monkeypatch.setattr(theme, "_palette", None)
    monkeypatch.setattr(theme, "_current_theme", "system")
    monkeypatch.setattr(wx, "CallAfter", lambda function, *args: made.later.append((function, args)))
    # The drawn lists have their own tests (test_wa_views_native.py).
    monkeypatch.setattr(wa_views, "install", lambda window: None)
    made = hidden_frame(size=(1000, 700))
    made.later = []
    yield made
    made.Destroy()


def run_later(frame):
    waiting, frame.later[:] = list(frame.later), []
    for function, args in waiting:
        function(*args)


def children_of(window):
    found = []
    for child in window.GetChildren():
        found += [child] + children_of(child)
    return found


@needs_windows
class TestApplying:
    def test_tab_order_and_controls_stay(self, frame):
        window = build_window(frame)
        before = children_of(frame)
        shown = [control.IsShown() for control in before]
        layout.apply_for_current_theme(window)
        after = children_of(frame)
        title = window.conversations_panel._wa_title
        assert [control for control in after if control is not title] == before
        assert window.conversations_panel.GetChildren()[-1] is title
        assert [control.IsShown() for control in before] == shown

    def test_where_things_are(self, frame):
        window = build_window(frame)
        layout.apply_for_current_theme(window)
        panel = window.conversations_panel
        lst, chat = panel.conversations_list.GetRect(), panel.conversation_panel.GetRect()
        assert chat.x > lst.x + lst.width and lst.width == layout.column_width(panel.GetParent().GetSize().width, 100, 4) - 10
        assert chat.width > lst.width
        header, search = panel._conv_data_btn.GetRect(), panel._search_open_btn.GetRect()
        assert search.x > header.x + header.width - 1 and header.Intersects(wx.Rect(header.x, search.y, 9, 9))
        emoji, field, record = (control.GetRect() for control in (
            panel._emoji_btn, panel.message_field, panel._record_voice_system_btn))
        assert emoji.x + emoji.width <= field.x and field.x + field.width <= record.x
        assert record.x + record.width <= chat.width
        assert window.navigation_panel.GetSize().width == 64

    @pytest.mark.parametrize("visible", [
        ("_group_call_unavailable_btn", "_pending_mentions_panel"), ("_remove_quote_btn", "send_message_btn")])
    def test_the_result_does_not_depend_on_the_open_chat(self, frame, visible):
        window = build_window(frame, visible=visible)
        layout.apply_for_current_theme(window)
        panel = window.conversations_panel
        rows = panel.conversation_panel.GetSizer()
        assert rows.GetItem(0).GetSizer().GetItem(panel._search_open_btn, recursive=True) is not None
        composer = panel.message_field.GetContainingSizer()
        assert composer.GetItem(panel._record_voice_system_btn) is not None

    def test_the_field_keeps_room_in_a_narrow_window_with_large_text(self, frame):
        frame.SetSize((900, 700))
        window = build_window(frame, visible=("_remove_quote_btn",))
        window.settings = {"user_interface": {"font_scale_percent": 200}}
        layout.apply_for_current_theme(window)
        frame.Layout()
        panel = window.conversations_panel
        assert panel.message_field.GetSize().width >= 160
        record = panel._record_voice_system_btn.GetRect()
        assert record.x + record.width <= panel.conversation_panel.GetClientSize().width

    def test_a_field_that_wraps_keeps_its_width(self, frame):
        window = build_window(frame, wraps=True)
        layout.apply_for_current_theme(window)
        frame.Layout()
        from ui.conversation_panel.composer import wrapped_field_width
        field = window.conversations_panel.message_field
        plain = 300                     # the width it had, for the font it had
        assert field.GetMinSize().width == wrapped_field_width(field, {}) + 24 > plain
        window.settings = {"user_interface": {"message_field_wrap_columns": 60, "font_scale_percent": 200}}
        layout.apply_for_current_theme(window)
        frame.Layout()
        assert field.GetMinSize().width == wrapped_field_width(field, window.settings) + 24
        assert window.conversations_panel._emoji_btn.GetPosition().y > \
            window.conversations_panel.message_field.GetPosition().y

    @pytest.mark.parametrize("width,percent", [(768, 150), (640, 100), (640, 200)])
    def test_the_field_and_the_name_are_never_squeezed_out(self, frame, width, percent):
        frame.SetSize((1200, 700))
        window = build_window(frame, visible=("send_message_btn",))
        window.settings = {"user_interface": {"font_scale_percent": percent}}
        layout.apply_for_current_theme(window)
        order = children_of(frame)
        frame.SetSize((width, 700))
        frame.Layout()
        panel = window.conversations_panel
        room = panel.conversation_panel.GetClientSize().width
        for main, icon in ((panel.message_field, panel._emoji_btn), (panel._conv_data_btn, panel._video_call_btn)):
            assert main.GetSize().width >= min(160, room - 28)
            assert icon.GetPosition().y >= main.GetPosition().y + main.GetSize().height
        assert children_of(frame) == order
        frame.SetSize((1200, 700))      # room again: beside the field again
        frame.Layout()
        assert panel._emoji_btn.GetPosition().y < panel.message_field.GetPosition().y + panel.message_field.GetSize().height

    def test_captions_take_no_room_and_keep_their_text(self, frame):
        window = build_window(frame)
        layout.apply_for_current_theme(window)
        frame.Layout()
        label = window.conversations_panel.search_label
        label.SetFont(label.GetFont().Scaled(2))        # Ctrl and plus
        label.SetLabel("Search all chats")              # another language
        frame.Layout()
        assert tuple(label.GetSize()) == (1, 1) and label.IsShown()
        assert label.GetLabel() == "Search all chats"

    def test_every_search_field_says_what_it_is(self, frame):
        window = build_window(frame)
        layout.apply_for_current_theme(window)
        assert [panel.search_field.GetHint() for panel in (
            window.conversations_panel, window.archived_conversations_panel,
            window.locked_conversations_panel)] == ["Search chats", "Search archived", "Search locked"]

    def test_applying_again_follows_the_language_and_the_font_size(self, frame):
        window = build_window(frame)
        layout.apply_for_current_theme(window)
        panel = window.conversations_panel
        sizers = panel.GetSizer(), panel.conversation_panel.GetSizer()
        side, title = panel._emoji_btn.GetMinSize().width, panel._wa_title.GetFont().GetPointSize()
        controls = len(children_of(frame))
        window.i18n.t = lambda key: "&Conversas"
        panel._emoji_btn.SetLabel("Emoji (3)")
        window.settings = {"user_interface": {"font_scale_percent": 150}}
        layout.apply_for_current_theme(window)
        assert panel._wa_title.GetLabel() == "Conversas"
        assert panel._emoji_btn.GetToolTipText() == "Emoji (3)"
        assert panel._emoji_btn.GetMinSize().width == side * 1.5
        assert panel._wa_title.GetFont().GetPointSize() > title
        assert len(children_of(frame)) == controls
        assert (panel.GetSizer(), panel.conversation_panel.GetSizer()) == sizers

    def test_the_column_does_not_grow_by_itself(self, frame):
        window = build_window(frame)
        layout.apply_for_current_theme(window)
        lst = window.conversations_panel.conversations_list
        frame.Layout()
        width = lst.GetSize().width
        for _ in range(5):
            lst.SetColumnWidth(0, lst.GetClientSize().width)
            frame.Layout()
        assert lst.GetSize().width == width

    def test_an_archived_chat_sits_beside_the_archived_list(self, frame):
        window = build_window(frame)
        layout.apply_for_current_theme(window)
        panel, archived = window.conversations_panel, window.archived_conversations_panel
        frame.later.clear()
        panel.conversations_list.Hide()
        archived.Show()
        assert frame.later                          # following Show and Hide by itself
        run_later(frame)
        assert panel.GetPosition().x >= archived.GetPosition().x + archived.GetSize().width
        assert panel.GetPosition().y == archived.GetPosition().y and archived.GetSize().width < 450
        assert not panel._wa_title.IsShown()
        assert panel.conversation_panel.GetSize().width > panel.GetSize().width - 20
        panel.conversations_list.Show()
        archived.Hide()
        run_later(frame)
        assert panel._wa_title.IsShown()
        assert panel.conversation_panel.GetPosition().x > 300

    def test_a_locked_chat_sits_on_the_right_of_the_locked_list(self, frame):
        window = build_window(frame)
        layout.apply_for_current_theme(window)
        order = children_of(frame)
        window.conversations_panel.conversations_list.Hide()
        window.locked_conversations_panel.Show()
        run_later(frame)
        locked, chat = window.locked_conversations_panel, window.conversations_panel
        assert locked.GetPosition().x == 0 and chat.GetPosition().x >= locked.GetSize().width
        assert children_of(frame) == order

    def test_a_chat_column_that_fails_puts_the_conversation_back_too(self, frame, monkeypatch):
        window = build_window(frame)
        inner = window.conversations_panel.conversation_panel
        before = [item.GetWindow() for item in inner.GetSizer().GetChildren()]
        monkeypatch.setattr(layout, "_arrange_chat_column", lambda panel: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            layout.apply_for_current_theme(window)
        assert [item.GetWindow() for item in inner.GetSizer().GetChildren()] == before
        assert inner.GetSizer().GetOrientation() == wx.VERTICAL

    def test_only_the_status_viewer_goes_on_the_right(self, frame):
        window = build_window(frame)
        layout.apply_for_current_theme(window)
        status = window.status_panel
        assert status.GetSizer().GetItem(status._viewer_panel) is not None
        assert window.calls_panel.GetSizer().GetItemCount() == 1

    def test_a_failure_puts_the_conversation_back(self, frame, monkeypatch):
        window = build_window(frame)
        panel = window.conversations_panel
        inner, outer = panel.conversation_panel.GetSizer(), panel.GetSizer()
        rects = [control.GetRect() for control in children_of(panel)]
        calls = []

        def broken(*args):
            calls.append(1)
            if len(calls) == 5:
                raise ValueError("x")
            return add_row(*args)
        add_row = layout._add_row
        monkeypatch.setattr(layout, "_add_row", broken)
        with pytest.raises(ValueError):
            layout.apply_for_current_theme(window)
        frame.Layout()
        assert panel.conversation_panel.GetSizer() is inner and panel.GetSizer() is outer
        assert [control.GetRect() for control in children_of(panel)] == rects

    def test_a_side_panel_that_fails_does_not_stop_the_rest(self, frame):
        window = build_window(frame)
        del window.locked_conversations_panel.search_field
        window.calls_panel._lists = {"all": None}
        layout.apply_for_current_theme(window)
        assert window.conversations_panel._wa_title.GetLabel()

    @pytest.mark.parametrize("name", ["dark", "light", "system"])
    def test_the_outlines_are_drawn_in_every_theme(self, frame, monkeypatch, name):
        monkeypatch.setattr(theme, "_current_theme", name)
        monkeypatch.setattr(theme, "_palette", theme.palette_for(name))
        window = build_window(frame)
        layout.apply_for_current_theme(window)
        surface = window.conversations_panel._wa_surface
        bitmap = wx.Bitmap(1000, 700)
        dc = wx.MemoryDC(bitmap)
        dc.SetBackground(wx.Brush(wx.Colour("#808080")))
        dc.Clear()
        surface.paint(dc)
        dc.SelectObject(wx.NullBitmap)
        (field, room), = surface.fields
        rect = surface._around(field, room)
        image = bitmap.ConvertToImage()
        column = {image.GetRed(rect.x + rect.width // 2, y) for y in range(rect.y - 1, rect.y + 5)}
        assert len(column) >= 3                     # outside, outline, inside


@needs_windows
@pytest.mark.parametrize("percent", [100, 200])
def test_the_chat_header_fits_its_text(frame, percent):
    window = build_window(frame)
    window.settings = {"user_interface": {"font_scale_percent": percent}}
    asked = []
    window._wa_avatars = SimpleNamespace(add_listener=lambda function: None, bitmap=lambda jid, size: None,
                                         show=lambda owner, rows: asked.append(rows))
    panel = window.conversations_panel
    header = ChatHeader(panel, panel._conv_data_btn)
    lines = sum(header.fonts[name].GetPixelSize().height for name in ("name", "small"))
    assert panel._conv_data_btn.GetMinSize().height >= max(64, lines)
    row = header.row()
    assert (row.title, row.subtitle, row.group) == ("Ana", "online", False)
    bitmap = wx.Bitmap(400, 120)
    dc = wx.MemoryDC(bitmap)
    header.paint(dc)
    dc.SelectObject(wx.NullBitmap)
    assert asked == [[]]                            # nothing is asked for a hidden chat
    panel.conversation = None
    assert header.row().title == "Ana, online"


@needs_windows
def test_search_text_follows_a_live_change_of_theme(frame):
    """Typed text kept the old theme's colour on the new theme's field."""
    window = build_window(frame)
    layout.apply_for_current_theme(window)
    field = window.conversations_panel.search_field
    seen = []
    for palette in (theme.DARK, theme.LIGHT, None):
        theme._theme_one(field, palette)
        seen.append((field.GetForegroundColour().GetAsString(wx.C2S_HTML_SYNTAX),
                     field.GetBackgroundColour().GetAsString(wx.C2S_HTML_SYNTAX)))
    assert seen[:2] == [(theme.DARK.text, theme.DARK.field), (theme.LIGHT.text, theme.LIGHT.field)]
    assert seen[2] == tuple(wx.SystemSettings.GetColour(key).GetAsString(wx.C2S_HTML_SYNTAX)
                            for key in (wx.SYS_COLOUR_WINDOWTEXT, wx.SYS_COLOUR_WINDOW))
