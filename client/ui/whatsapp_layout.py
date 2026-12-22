"""WhatsApp-like arrangement of the main window, used with a colour theme.

The controls themselves are untouched: same windows, same parents, same
creation order -- and creation order is what Tab and the screen reader
follow. Only the sizers that place them on screen change:

* the chat list and its search/filter controls become a fixed-width column
  on the left, the open conversation fills the rest on the right;
* runs of buttons that used to sit one per line become one wrapping row;
* the single-column chat and message lists span their full width, without
  the column header, with taller rows and a larger font;
* message rows take WhatsApp's bubble colours: what you sent in green,
  what you received in the panel colour.

Applied once per window when "WhatsApp-style layout" is ticked in Settings >
Interface (main_window/appearance.py). Unticking it takes effect when WinZapp
restarts.
"""

from __future__ import annotations

import logging
import sys

import wx

LEFT_COLUMN_WIDTH = 400
NAV_WIDTH = 64
# The search box must stand out from the column it sits in (#202C33 dark).
SEARCH_FIELD_COLOURS = {True: "#2A3942", False: "#F0F2F5"}
LIST_POINT_SIZE = 11
ROW_HEIGHT = 30

# Message-row colours per theme: (background of the list, sent, received, text).
BUBBLES = {
    True: ("#0B141A", "#005C4B", "#202C33", "#E9EDEF"),    # dark
    False: ("#EFEAE2", "#D9FDD3", "#FFFFFF", "#111B21"),   # light
}
SECONDARY_TEXT = {True: "#8696A0", False: "#667781"}

_MARK = "_winzapp_whatsapp_layout"


def message_row_kind(msg) -> "str | None":
    """'out' for a message you sent, 'in' for one you received, None for
    rows that are not messages (date/unread separators, typing row)."""
    if not isinstance(msg, dict):
        return None
    if msg.get("_separator") or msg.get("is_separator") or msg.get("separator"):
        return None
    key = msg.get("key")
    if not isinstance(key, dict) or not key.get("id"):
        return None
    return "out" if key.get("fromMe") or msg.get("fromMe") else "in"


def group_button_runs(kinds):
    """Split a sequence of item kinds into runs: consecutive "button" items
    become one group, everything else stays alone. Returns lists of indexes.

    >>> group_button_runs(["x", "button", "button", "x", "button"])
    [[0], [1, 2], [3], [4]]
    """
    groups, run = [], []
    for index, kind in enumerate(kinds):
        if kind == "button":
            run.append(index)
            continue
        if run:
            groups.append(run)
            run = []
        groups.append([index])
    if run:
        groups.append(run)
    return groups


def group_button_rows(kinds):
    """Like group_button_runs, but "hidden" items between buttons do not
    break a row: they are returned as extras placed after it.
    Returns (row_indexes, extra_indexes) pairs.

    >>> group_button_rows(["button", "hidden", "button", "x"])
    [([0, 2], [1]), ([3], [])]
    """
    out, row, extras = [], [], []
    for index, kind in enumerate(kinds):
        if kind == "button":
            row.append(index)
        elif kind == "hidden" and row:
            extras.append(index)
        else:
            if row:
                out.append((row, extras))
                row, extras = [], []
            out.append(([index], []))
    if row:
        out.append((row, extras))
    return out


# ── Applying ─────────────────────────────────────────────────────────────────

def apply_for_current_theme(main_window) -> None:
    """Arrange the window like WhatsApp; colours follow the theme in use
    ("system" keeps Windows' colours but the same arrangement)."""
    from ui import theme
    palette = theme.palette_for(theme.current_theme())
    apply(main_window, None if palette is None else palette.dark)


def apply(main_window, dark) -> None:
    """Arrange the main window like WhatsApp (once) and recolour message rows.
    `dark` is True/False for a colour theme, None for Windows' own colours."""
    panel = getattr(main_window, "conversations_panel", None)
    if panel is None:
        return
    if not getattr(panel, _MARK, False):
        try:
            _arrange_conversations(panel)
            setattr(panel, _MARK, True)
        except Exception:
            logging.warning("[layout] WhatsApp layout not applied", exc_info=True)
            return
    try:
        _style_lists(panel, dark)
        _style_labels(panel, dark)
        _install_row_painter(panel, dark)
        header = getattr(panel, "_conv_data_btn", None)
        if header:
            install_chat_header(panel, header)
        _icon_buttons(panel)
        _vanish_captions(panel, dark)
        _round_fields(panel, dark)
        _no_label_tips(panel)
        _arrange_side_panels(main_window, dark)
        _colour_dividers(main_window, dark)
        from ui import wa_views
        wa_views.install(main_window)
    except Exception:
        logging.warning("[layout] list styling failed", exc_info=True)
    panel.Layout()
    main_window.Layout()


def _item_spec(item):
    target = item.GetWindow() or item.GetSizer()
    return target, item.GetProportion(), item.GetFlag(), item.GetBorder()


def _detach_all(sizer):
    specs = [_item_spec(item) for item in sizer.GetChildren()]
    for _ in range(len(specs)):
        sizer.Detach(0)
    return [spec for spec in specs if spec[0] is not None]


def _is_plain_button(target, flag):
    return (isinstance(target, wx.Button)
            and type(target).__name__ != "CommandLinkButton"
            and not flag & wx.EXPAND)


def _item_kind(target, flag):
    if _is_plain_button(target, flag):
        return "button"
    # Hidden strips (pending mentions, link previews...) between two buttons
    # would split the row; they go right after it instead.
    if isinstance(target, wx.Window) and not target.IsShown():
        return "hidden"
    return "x"


def _rebuild_with_button_rows(sizer, specs):
    kinds = [_item_kind(t, f) for t, _p, f, _b in specs]
    for group, extras in group_button_rows(kinds):
        if len(group) == 1:
            sizer.Add(*specs[group[0]])
        else:
            row = wx.WrapSizer(wx.HORIZONTAL)
            for index in group:
                row.Add(specs[index][0], 0, wx.RIGHT | wx.BOTTOM, 6)
            sizer.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 6)
        for index in extras:
            sizer.Add(*specs[index])


def _arrange_conversations(panel):
    outer = panel.GetSizer()
    conversation = getattr(panel, "conversation_panel", None)
    if outer is None or conversation is None:
        return
    specs = _detach_all(outer)
    left = wx.BoxSizer(wx.VERTICAL)
    # WhatsApp's column header: the big "Chats" title with the new-chat
    # button beside it. The title is plain text, never focused.
    new_chat = getattr(panel, "_new_conv_btn", None)
    title_row = wx.BoxSizer(wx.HORIZONTAL)
    try:
        title_text = panel.main_window.i18n.t("conversations")
    except Exception:
        title_text = ""
    title = wx.StaticText(panel, label=title_text)
    title.SetFont(wx.Font(wx.FontInfo(17).Bold()))
    title.winzapp_title = True
    title_row.Add(title, 1, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 12)
    if new_chat:
        title_row.Add(new_chat, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
    left.Add(title_row, 0, wx.EXPAND | wx.TOP | wx.BOTTOM, 8)
    right_specs = []
    for spec in specs:
        if spec[0] is conversation:
            right_specs.append(spec)
        elif spec[0] is new_chat:
            continue
        else:
            left.Add(*spec)
    left.SetMinSize((LEFT_COLUMN_WIDTH, -1))

    row = wx.BoxSizer(wx.HORIZONTAL)
    row.Add(left, 0, wx.EXPAND)
    # A thin divider, like WhatsApp's between chat list and chat. A static
    # line never takes the focus, so Tab order is unchanged.
    row.Add(_divider(panel), 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 4)
    row.Add(conversation, 1, wx.EXPAND)
    panel.SetSizer(row)  # deletes the emptied old sizer

    conv_sizer = conversation.GetSizer()
    if conv_sizer is not None:
        conv_specs = _detach_all(conv_sizer)
        new_conv = wx.BoxSizer(wx.VERTICAL)
        _rebuild_conversation(panel, new_conv, conv_specs)
        conversation.SetSizer(new_conv)


def _absorb(specs, start):
    """Buttons (and hidden strips) right after `start`: (buttons, extras, next)."""
    buttons, extras, j = [], [], start
    while j < len(specs):
        kind = _item_kind(specs[j][0], specs[j][2])
        if kind == "button":
            buttons.append(j)
        elif kind == "hidden":
            extras.append(j)
        else:
            break
        j += 1
    return buttons, extras, j


def _rebuild_conversation(panel, sizer, specs):
    """WhatsApp's chat column: a header bar (chat name, then the chat's
    buttons on the right), the messages, and one composer bar at the bottom
    (emoji and attach left of the field, recording buttons right of it)."""
    header = getattr(panel, "_conv_data_btn", None)
    field = getattr(panel, "message_field", None)
    composer_left = {getattr(panel, "_emoji_btn", None), getattr(panel, "_add_attachment_btn", None)}
    rest, i = [], 0
    while i < len(specs):
        target = specs[i][0]
        if target is header or target is field:
            buttons, extras, j = _absorb(specs, i + 1)
            # A field label right before the composer stays above it.
            bar = wx.BoxSizer(wx.HORIZONTAL)
            if target is field:
                for index in buttons:
                    if specs[index][0] in composer_left:
                        bar.Add(specs[index][0], 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
                bar.Add(field, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
                for index in buttons:
                    if specs[index][0] not in composer_left:
                        bar.Add(specs[index][0], 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 6)
            else:
                bar.Add(header, 1, wx.EXPAND)
                for index in buttons:
                    bar.Add(specs[index][0], 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 6)
            _rebuild_with_button_rows(sizer, rest)
            rest = []
            sizer.Add(bar, 0, wx.EXPAND | wx.ALL, 6)
            for index in extras:
                sizer.Add(*specs[index])
            i = j
            continue
        rest.append(specs[i])
        i += 1
    _rebuild_with_button_rows(sizer, rest)


def _fill_single_column(lst, fixed=None):
    """One column as wide as the list. `fixed` lists (chat list, navigation)
    get a constant width instead: a report list's best size is the sum of
    its columns, so following the list's own width there would feed back
    into its sizer and widen it step by step."""
    if fixed:
        lst.SetColumnWidth(0, fixed)
        return

    def on_size(event):
        event.Skip()
        try:
            if lst.GetColumnCount() == 1:
                width = lst.GetClientSize().width - 24  # room for the scroll bar
                if width > 20 and abs(lst.GetColumnWidth(0) - width) > 6:
                    lst.SetColumnWidth(0, width)
        except Exception:
            pass
    lst.Bind(wx.EVT_SIZE, on_size)
    wx.CallAfter(lambda: lst and on_size(wx.SizeEvent(lst.GetSize())))


def _bigger_font(win, size=LIST_POINT_SIZE):
    font = win.GetFont()
    if font.GetPointSize() < size:
        font.SetPointSize(size)
        win.SetFont(font)


def _flat(win):
    """No 3D border: WhatsApp's lists and fields are flat surfaces."""
    style = win.GetWindowStyleFlag()
    win.SetWindowStyleFlag((style & ~wx.BORDER_MASK) | wx.BORDER_NONE)
    win.Refresh()


def _style_list(lst, fixed=None):
    if getattr(lst, "_winzapp_list_styled", False):
        return
    lst._winzapp_list_styled = True
    _bigger_font(lst)
    _flat(lst)
    if isinstance(lst, wx.ListCtrl):
        lst.SetWindowStyleFlag(lst.GetWindowStyleFlag() | wx.LC_NO_HEADER)
        # A 1-pixel-wide image list is the standard way to make ListView
        # rows taller; items keep image -1, so nothing is drawn.
        images = wx.ImageList(1, ROW_HEIGHT)
        lst.AssignImageList(images, wx.IMAGE_LIST_SMALL)
        _fill_single_column(lst, fixed)


def _style_lists(panel, dark):
    main_window = getattr(panel, "main_window", None)
    nav = getattr(getattr(main_window, "navigation_panel", None), "nav_list", None)
    chats = getattr(panel, "conversations_list", None)
    if chats:
        _style_list(chats, fixed=LEFT_COLUMN_WIDTH - 40)
    if nav:
        _style_list(nav, fixed=NAV_WIDTH - 30)
        nav_panel = nav.GetParent()
        nav_panel.SetMinSize((NAV_WIDTH, -1))
        nav_panel.SetMaxSize((NAV_WIDTH, -1))
        nav.SetMinSize((NAV_WIDTH - 10, -1))
    for lst in getattr(panel, "_message_list_controls", {}).values():
        if lst:
            _style_list(lst)
    for name in ("message_field", "search_field"):
        field = getattr(panel, name, None)
        if field and not getattr(field, "_winzapp_field_styled", False):
            field._winzapp_field_styled = True
            _bigger_font(field)
            _flat(field)
    for lst in getattr(panel, "_message_list_controls", {}).values():
        if lst:
            lst.SetBackgroundColour(wx.Colour(BUBBLES[dark][0]) if dark is not None else wx.NullColour)
            lst.Refresh()


def _style_labels(panel, dark):
    """Field captions in WhatsApp's secondary grey: still there for the
    screen reader, quieter for the eye. Windows' colours keep them plain."""
    colour = wx.Colour(SECONDARY_TEXT[dark]) if dark is not None else wx.NullColour

    def walk(win):
        for child in win.GetChildren():
            if type(child) is wx.StaticText and not getattr(child, "winzapp_title", False):
                child.SetForegroundColour(colour)
                child.winzapp_keep_colours = dark is not None
                child.Refresh()
            walk(child)

    walk(panel)


# ── Icon buttons, captions, rounded fields ───────────────────────────────────

# attribute on ConversationsPanel -> (glyph, primary)
ICON_BUTTONS = {
    "_new_conv_btn": ("\uE710", True),
    "_wa_list_reload": ("\uE72C", False),
    "_wa_list_manage": ("\uE8FD", False),
    "_search_open_btn": ("\uE721", False),
    "_video_call_btn": ("\uE714", False),
    "_voice_call_btn": ("\uE717", False),
    "_pinned_messages_btn": ("\uE718", False),
    "_emoji_btn": ("\uE76E", False),
    "_add_attachment_btn": ("\uE723", False),
    "record_voice_message_btn": ("\uE720", False),
    "send_message_btn": ("\uE724", True),
    "_record_voice_alt_btn": ("\uE8D6", False),
    "_record_voice_system_btn": ("\uE7F4", False),
}

# Captions WhatsApp does not show. They stay in the window, at their place
# in the tab order, so the screen reader still reads them as the names of
# the fields after them; on screen they shrink to nothing.
VANISHING_CAPTIONS = ("search_label", "_wa_list_label", "conversations_label", "messages_label")


def _icon_buttons(panel):
    from ui import theme
    for name, (glyph, primary) in ICON_BUTTONS.items():
        button = getattr(panel, name, None)
        if not button:
            continue
        button.winzapp_icon = glyph
        button.winzapp_icon_primary = primary
        button.winzapp_always_flat = True
        # The label is what NVDA reads; on screen it shows as the tooltip.
        button.SetToolTip(theme.strip_mnemonic(button.GetLabel()))
        theme.install_flat_button(button)
        button.SetMinSize((40, 40))
        button.SetSize((40, 40))
        button.Refresh()
    for child in _all_children(panel):
        if isinstance(child, wx.Button) and type(child).__name__ != "CommandLinkButton":
            child.winzapp_always_flat = True
            theme.install_flat_button(child)


def _all_children(win):
    for child in win.GetChildren():
        yield child
        yield from _all_children(child)


def _vanish_captions(panel, dark):
    nav = getattr(getattr(panel, "main_window", None), "navigation_panel", None)
    labels = [getattr(panel, name, None) for name in VANISHING_CAPTIONS]
    labels.append(getattr(nav, "nav_label", None))
    for label in labels:
        if not label:
            continue
        font = label.GetFont()
        font.SetPointSize(1)
        label.SetFont(font)
        parent = label.GetParent()
        label.SetForegroundColour(parent.GetBackgroundColour())
        label.winzapp_keep_colours = True
        label.SetMinSize((1, 1))
        label.Refresh()


def _no_label_tips(panel):
    """The lists under the WhatsApp views must not pop up their own
    "label tips" (the truncated row text in a black box) over them."""
    if sys.platform != "win32":
        return
    import ctypes
    nav = getattr(getattr(panel, "main_window", None), "navigation_panel", None)
    lists = [getattr(panel, "conversations_list", None), getattr(nav, "nav_list", None)]
    lists += list(getattr(panel, "_message_list_controls", {}).values())
    _no_label_tips_for(lists)


def _round_fields(panel, dark=None):
    """Rounded backgrounds behind the borderless search and message fields,
    painted by their parent, plus inner margins so text does not touch the
    edge."""
    for name in ("search_field", "message_field"):
        field = getattr(panel, name, None)
        if not field:
            continue
        if sys.platform == "win32":
            try:
                import ctypes
                # EM_SETMARGINS, EC_LEFTMARGIN | EC_RIGHTMARGIN
                ctypes.windll.user32.SendMessageW(field.GetHandle(), 0xD3, 3, (12 << 16) | 12)
            except Exception:
                pass
        if name == "search_field":
            field.SetMinSize((-1, 34))
            field.winzapp_margin = 12
            _no_scrollbars(field)
            label = getattr(panel, "search_label", None)
            if label:
                field.SetHint(label.GetLabel().replace("&", ""))
            if dark is not None:
                field.SetBackgroundColour(wx.Colour(SEARCH_FIELD_COLOURS[dark]))
                field.winzapp_keep_colours = True
                field.Refresh()
        elif sys.platform == "win32":
            # No scroll bars on the message box: WhatsApp's is a plain
            # rounded field. The text still scrolls with the caret.
            try:
                import ctypes
                user32 = ctypes.windll.user32
                hwnd = field.GetHandle()
                style = user32.GetWindowLongW(hwnd, -16)
                user32.SetWindowLongW(hwnd, -16, style & ~(0x00100000 | 0x00200000))
                user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)
            except Exception:
                pass
            field.SetMinSize((-1, 44))
        parent = field.GetParent()
        fields = getattr(parent, "_winzapp_round_fields", None)
        if fields is None:
            fields = parent._winzapp_round_fields = []
            parent.Bind(wx.EVT_PAINT, lambda e, p=parent: _paint_round_fields(e, p))
        if field not in fields:
            fields.append(field)
        parent.Refresh()


def _paint_round_fields(event, parent):
    dc = wx.PaintDC(parent)
    gc = wx.GraphicsContext.Create(dc)
    for field in getattr(parent, "_winzapp_round_fields", []):
        if not field or not field.IsShown():
            continue
        rect = field.GetRect()
        rect.Inflate(5, 5)
        gc.SetBrush(wx.Brush(field.GetBackgroundColour()))
        gc.SetPen(wx.TRANSPARENT_PEN)
        gc.DrawRoundedRectangle(rect.x, rect.y, rect.width, rect.height, min(20, rect.height / 2))


# ── Archived, locked, calls, status ──────────────────────────────────────────

def _side_panels(main_window):
    """(panel, list-holding control, title label, captions to hide, fields)."""
    out = []
    archived = getattr(main_window, "archived_conversations_panel", None)
    if archived is not None:
        out.append((archived, getattr(archived, "conversations_list", None),
                    getattr(archived, "conversations_label", None),
                    [getattr(archived, "search_label", None)],
                    [getattr(archived, "search_field", None)]))
    locked = getattr(main_window, "locked_conversations_panel", None)
    if locked is not None:
        out.append((locked, getattr(locked, "conversations_list", None),
                    getattr(locked, "heading", None),
                    [getattr(locked, "search_label", None)],
                    [getattr(locked, "search_field", None)]))
    calls = getattr(main_window, "calls_panel", None)
    if calls is not None:
        captions = list((getattr(calls, "_list_labels", None) or {}).values())
        out.append((calls, getattr(calls, "notebook", None), None, captions, []))
    status = getattr(main_window, "status_panel", None)
    if status is not None:
        out.append((status, getattr(status, "_status_list", None), None,
                    [getattr(status, "_list_label", None)],
                    [getattr(status, "_reply_field", None)]))
    return out


def _arrange_side_panels(main_window, dark):
    from ui import theme
    for panel, anchor, title, captions, fields in _side_panels(main_window):
        try:
            if not getattr(panel, _MARK, False) and anchor is not None:
                _split_left_column(panel, anchor)
                setattr(panel, _MARK, True)
            if title:
                font = title.GetFont()
                font.SetPointSize(17)
                font.SetWeight(wx.FONTWEIGHT_BOLD)
                title.SetFont(font)
                title.winzapp_title = True
            for label in captions:
                if label:
                    _vanish(label)
            for field in fields:
                if field and not getattr(field, "_winzapp_field_styled", False):
                    field._winzapp_field_styled = True
                    _bigger_font(field)
                    _flat(field)
                    field.SetMinSize((-1, 34))
                    _no_scrollbars(field)
                    _register_round_field(field)
            for child in _all_children(panel):
                if isinstance(child, wx.Button) and type(child).__name__ != "CommandLinkButton":
                    child.winzapp_always_flat = True
                    theme.install_flat_button(child)
            _no_label_tips_for([anchor] + [c for c in _all_children(panel) if isinstance(c, wx.ListCtrl)])
            panel.Layout()
        except Exception:
            logging.warning("[layout] %s not arranged", type(panel).__name__, exc_info=True)


def _split_left_column(panel, anchor):
    """Everything up to the panel's list goes into a fixed-width left column,
    as in WhatsApp; what follows it (a status viewer, a composer) fills the
    right side."""
    outer = panel.GetSizer()
    if outer is None:
        return
    specs = _detach_all(outer)
    target = anchor
    index = next((i for i, spec in enumerate(specs) if spec[0] is target), None)
    if index is None:
        # The list may sit inside a sub-sizer; keep everything on the left.
        index = len(specs) - 1
    left = wx.BoxSizer(wx.VERTICAL)
    right = wx.BoxSizer(wx.VERTICAL)
    for i, spec in enumerate(specs):
        (left if i <= index else right).Add(*spec)
    left.SetMinSize((LEFT_COLUMN_WIDTH, -1))
    row = wx.BoxSizer(wx.HORIZONTAL)
    row.Add(left, 0, wx.EXPAND)
    row.Add(_divider(panel), 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 4)
    row.Add(right, 1, wx.EXPAND)
    panel.SetSizer(row)


def _divider(parent):
    """A thin vertical line between the list column and the rest. Static
    text never takes the focus, so Tab order is unchanged."""
    line = wx.StaticText(parent, label="", size=(1, -1))
    line.winzapp_divider = True
    line.winzapp_keep_colours = True
    return line


def _colour_dividers(win, dark):
    colour = wx.Colour("#222D34" if dark else "#D1D7DB") if dark is not None         else wx.SystemSettings.GetColour(wx.SYS_COLOUR_3DSHADOW)
    for child in _all_children(win):
        if getattr(child, "winzapp_divider", False):
            child.SetBackgroundColour(colour)
            child.Refresh()


def _no_scrollbars(field):
    """Drop a text field's scroll bars (TE_DONTWRAP gives single-line fields
    a horizontal one, shown once the field is tall enough; NVDA then read
    its "Page right" button). The text still scrolls with the caret."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = field.GetHandle()
        style = user32.GetWindowLongW(hwnd, -16)
        user32.SetWindowLongW(hwnd, -16, style & ~(0x00100000 | 0x00200000))
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)
    except Exception:
        pass


def _vanish(label):
    font = label.GetFont()
    font.SetPointSize(1)
    label.SetFont(font)
    label.SetForegroundColour(label.GetParent().GetBackgroundColour())
    label.winzapp_keep_colours = True
    label.SetMinSize((1, 1))
    label.Refresh()


def _no_label_tips_for(lists):
    if sys.platform != "win32":
        return
    import ctypes
    user32 = ctypes.windll.user32
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    for lst in lists:
        if isinstance(lst, wx.ListCtrl):
            hwnd = lst.GetHandle()
            # LVM_SETEXTENDEDLISTVIEWSTYLE: clear LVS_EX_LABELTIP and LVS_EX_INFOTIP
            user32.SendMessageW(hwnd, 0x1036, 0x4000 | 0x0400, 0)
            # ...and switch its tooltip control off (LVM_GETTOOLTIPS, TTM_ACTIVATE)
            tips = user32.SendMessageW(hwnd, 0x104E, 0, 0)
            if tips:
                user32.SendMessageW(tips, 0x0401, 0, 0)


def _register_round_field(field):
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.SendMessageW(field.GetHandle(), 0xD3, 3, (12 << 16) | 12)
        except Exception:
            pass
    parent = field.GetParent()
    fields = getattr(parent, "_winzapp_round_fields", None)
    if fields is None:
        fields = parent._winzapp_round_fields = []
        parent.Bind(wx.EVT_PAINT, lambda e, p=parent: _paint_round_fields(e, p))
    if field not in fields:
        fields.append(field)
    parent.Refresh()


# ── Chat header ──────────────────────────────────────────────────────────────

def header_texts(name, note, label):
    """(title, subtitle) shown in the chat header: the chat's name big, and
    what the note adds to it (participants, phone...) underneath; the
    button's own label ("Group info") when there is nothing else."""
    name = (name or "").strip()
    note = (note or "").strip()
    if not name:
        return (note or label or "").strip(), ""
    subtitle = note
    if subtitle.startswith(name):
        subtitle = subtitle[len(name):].lstrip(" ,;:-—")
    return name, subtitle or (label or "").strip()


def _header_colours(dark):
    if dark is None:
        get = wx.SystemSettings.GetColour
        return (get(wx.SYS_COLOUR_BTNFACE), get(wx.SYS_COLOUR_BTNTEXT),
                get(wx.SYS_COLOUR_GRAYTEXT), get(wx.SYS_COLOUR_HOTLIGHT))
    if dark:
        return (wx.Colour("#202C33"), wx.Colour("#E9EDEF"), wx.Colour("#8696A0"), wx.Colour("#00A884"))
    return (wx.Colour("#F0F2F5"), wx.Colour("#111B21"), wx.Colour("#667781"), wx.Colour("#008069"))


def install_chat_header(panel, button):
    """Draw the conversation-data button as WhatsApp's chat header: an
    initial in a circle, the chat's name, and a subtitle. Only its painting
    changes: it is still the same button, with the same name and shortcut
    for the screen reader."""
    if getattr(button, "_winzapp_header", False):
        button.Refresh()
        return
    button._winzapp_header = True
    button.SetMinSize((-1, 64))
    button.SetBackgroundStyle(wx.BG_STYLE_PAINT)

    def current_dark():
        from ui import theme
        palette = theme.palette_for(theme.current_theme())
        return None if palette is None else palette.dark

    def on_paint(_event):
        dc = wx.AutoBufferedPaintDC(button)
        bg, fg, secondary, accent = _header_colours(current_dark())
        width, height = button.GetClientSize()
        dc.SetBackground(wx.Brush(bg))
        dc.Clear()
        title, subtitle = header_texts(
            getattr(panel, "conversation_name", "") if getattr(panel, "conversation", None) is not None else "",
            button.GetNote(), button.GetMainLabel())
        gc = wx.GraphicsContext.Create(dc)
        # Avatar: the profile picture, or the first letter in a circle.
        size = 44
        x, y = 12, (height - size) // 2
        jid = ((getattr(panel, "conversation", None) or {}).get("remoteJid", "")
               if getattr(panel, "conversation", None) is not None else "")
        picture = None
        if jid:
            try:
                from ui import wa_views
                picture = wa_views.avatars().bitmap(panel.main_window, jid, size)
                wa_views.avatars().add_listener(button) if not getattr(button, "_avatar_listening", False) else None
                button._avatar_listening = True
            except Exception:
                picture = None
        gc.SetBrush(wx.Brush(accent))
        gc.SetPen(wx.TRANSPARENT_PEN)
        if picture is not None and picture.IsOk():
            gc.DrawBitmap(picture, x, y, size, size)
        else:
            gc.DrawEllipse(x, y, size, size)
        initial = "" if (picture is not None and picture.IsOk()) else next((c for c in title if c.isalnum()), "")
        font = button.GetFont()
        big = wx.Font(font)
        big.SetPointSize(max(font.GetPointSize() + 4, 13))
        big.SetWeight(wx.FONTWEIGHT_BOLD)
        if initial:
            gc.SetFont(big, wx.Colour("#FFFFFF"))
            tw, th = gc.GetTextExtent(initial.upper())
            gc.DrawText(initial.upper(), x + (size - tw) / 2, y + (size - th) / 2)
        text_x = x + size + 14
        gc.SetFont(big, fg)
        _tw, title_h = gc.GetTextExtent(title or " ")
        small = wx.Font(font)
        small.SetPointSize(max(font.GetPointSize() + 1, 10))
        _sw, sub_h = gc.GetTextExtent(subtitle or " ") if subtitle else (0, 0)
        gc.SetFont(small, secondary)
        _sw, sub_h = gc.GetTextExtent(subtitle) if subtitle else (0, 0)
        total = title_h + (sub_h + 2 if subtitle else 0)
        top = (height - total) / 2
        gc.SetFont(big, fg)
        gc.Clip(text_x, 0, width - text_x - 12, height)
        gc.DrawText(title, text_x, top)
        if subtitle:
            gc.SetFont(small, secondary)
            gc.DrawText(subtitle, text_x, top + title_h + 2)
        gc.ResetClip()
        if button.HasFocus():
            gc.SetBrush(wx.TRANSPARENT_BRUSH)
            gc.SetPen(wx.Pen(accent, 2))
            gc.DrawRoundedRectangle(1, 1, width - 3, height - 3, 6)

    def refresh(event):
        event.Skip()
        button.Refresh()

    button.Bind(wx.EVT_PAINT, on_paint)
    button.Bind(wx.EVT_SET_FOCUS, refresh)
    button.Bind(wx.EVT_KILL_FOCUS, refresh)
    button.Bind(wx.EVT_SIZE, refresh)
    button.Refresh()


# ── Message bubbles ──────────────────────────────────────────────────────────

def _install_row_painter(panel, dark):
    panel._winzapp_bubble_dark = dark
    if dark is None:
        _clear_row_colours(panel)
    if getattr(panel, "_winzapp_row_timer", None) is not None:
        panel._winzapp_row_colours = {}
        return
    panel._winzapp_row_colours = {}
    timer = wx.Timer(panel)
    panel.Bind(wx.EVT_TIMER, lambda _e: _paint_rows(panel), timer)
    timer.Start(250)
    panel._winzapp_row_timer = timer


def _clear_row_colours(panel):
    for lst in getattr(panel, "_message_list_controls", {}).values():
        if isinstance(lst, wx.ListCtrl):
            for index in range(lst.GetItemCount()):
                lst.SetItemBackgroundColour(index, lst.GetBackgroundColour())
                lst.SetItemTextColour(index, lst.GetForegroundColour())
    panel._winzapp_row_colours = {}


def _paint_rows(panel):
    if getattr(panel, "_winzapp_bubble_dark", None) is None:
        return
    try:
        lst = getattr(panel, "messages_list", None)
        if not isinstance(lst, wx.ListCtrl) or not lst.IsShownOnScreen():
            return
        messages = getattr(panel, "_sorted_messages", None) or []
        count = lst.GetItemCount()
        if not count:
            return
        _bg, sent, received, text = BUBBLES[panel._winzapp_bubble_dark]
        cache = panel._winzapp_row_colours
        first = max(0, lst.GetTopItem())
        last = min(count, first + lst.GetCountPerPage() + 2)
        for index in range(first, last):
            msg = messages[index] if index < len(messages) else None
            is_separator = getattr(panel, "_is_separator", None)
            if msg is not None and is_separator is not None and is_separator(msg):
                msg = None
            kind = message_row_kind(msg)
            colour = sent if kind == "out" else received if kind == "in" else None
            key = (id(lst), index)
            if cache.get(key) == (colour, lst.GetItemText(index)):
                continue
            cache[key] = (colour, lst.GetItemText(index))
            lst.SetItemBackgroundColour(index, wx.Colour(colour) if colour else lst.GetBackgroundColour())
            lst.SetItemTextColour(index, wx.Colour(text))
    except Exception:
        logging.debug("[layout] row painting failed", exc_info=True)
