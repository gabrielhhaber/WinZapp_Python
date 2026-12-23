"""WhatsApp's message bubbles, drawn over the list of messages.

A native list has rows of one height, so bubbles cannot be painted inside it
as the other lists are (rows.py). This window covers the list instead. The
list underneath keeps the keyboard focus, its rows and its text: Tab, arrows,
shortcuts and the screen reader never meet this window, which cannot take the
focus. It turns mouse clicks into the list's own selection, activation and
context menu.

There is no timer: whatever changes the list's rows (follow_list()), its focus
or its place asks for one refresh, and a refresh works out only the rows on
screen.
"""

from __future__ import annotations

import logging
import sys

import wx

from ui.wa_views import drawing
from ui.wa_views.bubble_layout import (
    RowScroller, bubble_gap, layout_bubble, lines_in_view, reads_right_to_left, tick_space)
from ui.wa_views.colours import sender_colour
from ui.wa_views.message_content import message_at, row_content

#: Rows laid out and kept; the ones on screen are never dropped.
MAX_KEPT = 600


def follow_list(lst, inserted, deleted, cleared, changed):
    """Tell what is done to *lst*'s rows from Python, whichever of the two
    controls it is. The list's own methods still do the work."""
    def wrap(name, before=None):
        original = getattr(lst, name, None)
        if original is None:
            return

        def method(*args, **kwargs):
            result = original(*args, **kwargs)
            if before is not None and not in_block:
                before(*args)
            changed()
            return result
        setattr(lst, name, method)

    def wrap_block(name, tell):
        """A method that writes many rows (the list box has three). What it
        calls on the list is not told row by row: *tell* says it once."""
        original = getattr(lst, name, None)
        if original is None:
            return

        def method(rows_or_pos, *args, **kwargs):
            count = lst.GetItemCount()
            in_block.append(name)
            try:
                result = original(rows_or_pos, *args, **kwargs)
            finally:
                in_block.pop()
            tell(count, rows_or_pos, *args)
            changed()
            return result
        setattr(lst, name, method)

    def rows_inserted(count, pos, *_rest):
        for index in range(pos, pos + lst.GetItemCount() - count):
            inserted(index)

    def rows_deleted(count, rows):
        for index in rows:                  # highest first, so none moves another
            if 0 <= index < count:
                deleted(index)

    def rows_replaced(count, _texts):
        if lst.GetItemCount() != count:     # else the same rows, with other texts
            cleared()

    in_block = []
    in_insert = []

    def append(*args, **kwargs):
        # One control's Append() goes through InsertItem(), the other's does not.
        in_insert.clear()
        index = lst.GetItemCount()
        result = original_append(*args, **kwargs)
        if not in_insert:
            inserted(index)
        changed()
        return result

    original_append = lst.Append
    lst.Append = append
    wrap("InsertItem", lambda index, *_rest: (in_insert.append(index), inserted(index)))
    wrap("DeleteItem", lambda index: deleted(index))
    wrap("DeleteAllItems", lambda: cleared())
    wrap("SetItems", lambda _items: cleared())
    wrap_block("insert_rows", rows_inserted)
    wrap_block("delete_rows", rows_deleted)
    wrap_block("replace_rows", rows_replaced)
    for name in ("SetItemText", "SetItem", "RefreshItem", "SetSelection", "Thaw"):
        wrap(name)


class MessageView(wx.Window):
    def __init__(self, panel, lst):
        self.panel = panel
        self.lst = lst
        super().__init__(lst.GetParent(), style=wx.BORDER_NONE)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetCanFocus(False)
        self.fonts = drawing.fonts_for(panel.main_window)
        self.unit = 4
        self._line = {}
        self._kept = {}             # row key -> (content, width, Bubble)
        self._pending = False
        self._failed = False
        self._focus_key = None
        self._stick = True          # follow the last message
        self._pointer = None        # height of the mouse over the view
        self.scroller = RowScroller(self._height_of)
        self.scroller.reset(lst.GetItemCount())
        follow_list(lst, self._inserted, self._deleted, self._cleared, self.refresh_soon)
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_SET_FOCUS, lambda _event: self.lst.SetFocus())
        self.Bind(wx.EVT_LEFT_DOWN, self._on_click)
        self.Bind(wx.EVT_LEFT_DCLICK, self._on_double)
        self.Bind(wx.EVT_RIGHT_UP, self._on_right)
        self.Bind(wx.EVT_MOUSEWHEEL, self._on_wheel)
        self.Bind(wx.EVT_MOTION, self._on_motion)
        self.Bind(wx.EVT_LEAVE_WINDOW, self._on_leave)
        lst.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
        for event in (wx.EVT_SET_FOCUS, wx.EVT_KILL_FOCUS, wx.EVT_LIST_ITEM_FOCUSED
                      if isinstance(lst, wx.ListCtrl) else wx.EVT_LISTBOX):
            lst.Bind(event, self._on_list_event)
        for event in (wx.EVT_SIZE, wx.EVT_MOVE, wx.EVT_SHOW):
            lst.Bind(event, self._on_list_moved)
        lst.Bind(wx.EVT_DPI_CHANGED, self._on_dpi)
        clip_siblings(lst)
        self.apply()
        self.place()

    def AcceptsFocus(self):
        return False

    def AcceptsFocusFromKeyboard(self):
        return False

    # -- following the list --

    def _inserted(self, index):
        self.scroller.inserted(index)

    def _deleted(self, index):
        self.scroller.deleted(index)

    def _cleared(self):
        self.scroller.reset(self.lst.GetItemCount())
        self._stick = True
        self._focus_key = None      # the same row may be focused again
        self._name("")              # another chat's text must not stay

    def refresh_soon(self):
        """One refresh for all that happens before the window is idle."""
        if not self._pending:
            self._pending = True
            drawing.call_later(self._refresh_now)

    def _refresh_now(self):
        self._pending = False
        if self and self.lst:
            self.update_rows()
            self._name_pointed()
            self.Refresh(False)

    def _on_list_event(self, event):
        event.Skip()
        self.refresh_soon()

    def _on_list_moved(self, event):
        event.Skip()
        drawing.call_later(self._place_if_alive)

    def _on_dpi(self, event):
        event.Skip()
        drawing.call_later(lambda: self and self.apply())

    def _place_if_alive(self):
        if self and self.lst:
            self.place()

    def place(self):
        """Cover the list exactly while it is the one in use."""
        shown = self.lst.IsShown() and not self._failed
        if shown and self.GetRect() != self.lst.GetRect():
            self.SetSize(self.lst.GetRect())
        if shown != self.IsShown():
            self.Show(shown)
        if not shown:
            self._name("")
        if shown:
            self.Raise()
            self.refresh_soon()

    def apply(self):
        """The colours, the font size or the language changed."""
        self.fonts = drawing.fonts_for(self.panel.main_window)
        self.unit = max(4, self.FromDIP(4))
        self._kept.clear()
        dc = wx.ScreenDC()
        for name in ("body", "meta", "sender"):
            dc.SetFont(self.fonts[name])
            self._line[name] = dc.GetTextExtent("Ág")[1]
        self.refresh_soon()

    # -- rows --

    def _key(self, index):
        message = message_at(self.panel, index)
        identity = (message.get("key") or {}).get("id") if message is not None else None
        return identity or ("row", index)

    def _measures(self):
        dc = wx.ScreenDC()

        def measure(font):
            def width(text):
                dc.SetFont(font)
                return dc.GetTextExtent(text)[0] if text else 0
            return width
        return {name: measure(self.fonts[name]) for name in ("body", "meta", "sender")}

    def _bubble(self, index, look=False):
        """(content, Bubble) of a row; read again when *look*, and laid out
        again only when something in it changed."""
        key, width = self._key(index), self.GetClientSize().width
        kept = self._kept.get(key)
        if kept is not None and kept[1] == width and not look:
            return kept[0], kept[2]
        content = row_content(self.panel, index, self.lst.GetItemText(index))
        if kept is not None and kept[1] == width and kept[0] == content:
            return content, kept[2]
        bubble = layout_bubble(content, width, self._measures(), self._line, self.unit)
        self._kept.pop(key, None)
        self._kept[key] = (content, width, bubble)
        return content, bubble

    def _gap(self, index, kind):
        before = self._bubble(index - 1)[0].kind if index else ""
        return bubble_gap(before, kind, self.unit)

    def _height_of(self, index):
        content, bubble = self._bubble(index)
        return self._gap(index, content.kind) + bubble.total + \
            (2 * self.unit if index == self.scroller.count - 1 else 0)

    def update_rows(self):
        """Bring what is drawn up to date with the list."""
        scroller = self.scroller
        scroller.view = self.GetClientSize().height
        if not self.IsShown() or scroller.view <= 0 or self.GetClientSize().width <= 10 * self.unit:
            return
        count = self.lst.GetItemCount()
        if scroller.count != count:
            scroller.count = count
        if not count:
            self._kept.clear()
            self._focus_key = None
            return
        while len(self._kept) > MAX_KEPT:
            del self._kept[next(iter(self._kept))]
        before = {}
        for index, y, _height in scroller.rows():
            self._bubble(index, look=True)
            before[index] = y
        focused = self.lst.GetFocusedItem()
        if self._stick:
            scroller.to_bottom()
            now = {}
            for index, y, _height in scroller.rows():
                self._bubble(index, look=True)
                now[index] = y
            if self.lst.HasFocus() and before.get(focused, -1) >= 0 > now.get(focused, -1):
                scroller.show(focused)      # new messages stop short of pushing out the one being read
        key = self._key(focused) if 0 <= focused < count else None
        if key != self._focus_key:
            # Only a move of the focus brings its row into view: while someone
            # reads with the wheel, a tick or a new message leaves it alone.
            self._focus_key = key
            if key is not None and not (self._stick and focused == count - 1):
                scroller.show(focused, self._native_middle(focused))
        self._stick = scroller.at_bottom()

    def _native_middle(self, index):
        """Where the list itself has the row, for a magnifier that follows it."""
        if not isinstance(self.lst, wx.ListCtrl) or not self.lst.HasFocus():
            return None
        try:
            rect = self.lst.GetItemRect(index)
        except Exception:
            return None
        middle = rect.y + rect.height // 2
        return middle if 0 <= middle < self.scroller.view else None

    def _scroll(self, pixels):
        self.scroller.scroll(int(pixels))
        self._stick = self.scroller.at_bottom()
        for index, _y, _height in self.scroller.rows():
            self._bubble(index, look=True)
        self._name_pointed()
        self.Refresh(False)

    # -- mouse and keyboard --

    def _on_wheel(self, event):
        steps = event.GetWheelRotation() / max(1, event.GetWheelDelta())
        self._scroll(-steps * 24 * self.unit)

    def _on_list_key(self, event):
        """Ctrl+Up and Ctrl+Down scroll inside a message taller than the list,
        whose end no other key can bring on screen. For any other message the
        keys are the list's."""
        down = {wx.WXK_DOWN: 1, wx.WXK_NUMPAD_DOWN: 1, wx.WXK_UP: -1,
                wx.WXK_NUMPAD_UP: -1}.get(event.GetKeyCode())
        index = self.lst.GetFocusedItem()
        if (down and event.GetModifiers() == wx.MOD_CONTROL and self.IsShown()
                and 0 <= index < self.scroller.count and self._height_of(index) > self.scroller.view > 0):
            self._scroll(down * 12 * self.unit)
            return
        event.Skip()

    def hit(self, y) -> int:
        for index, top, height in self.scroller.rows():
            if top <= y < top + height:
                return index
        return -1

    def _focus_row(self, y) -> int:
        """Focus the row under the mouse. The row is looked for again by its
        message after each step: the focus on the first one loads older ones
        above it, and the menu would then act on another message."""
        index = self.hit(y)
        if index < 0:
            return -1
        key = self._key(index)
        self._focus_key = key           # clicked, so on screen already
        native = isinstance(self.lst, wx.ListCtrl)
        steps = (self.lst.Focus, self.lst.Select, self.lst.EnsureVisible) if native else (self._choose,)
        self.lst.SetFocus()
        for step in steps:
            index = self._row_of(key, index)
            if index < 0:
                break
            step(index)
        self.refresh_soon()
        return self._row_of(key, index)

    def _row_of(self, key, index) -> int:
        """Where the message *key*, last seen in row *index*, is now."""
        count = self.lst.GetItemCount()
        if 0 <= index < count and self._key(index) == key:
            return index
        return next((i for i in range(count) if self._key(i) == key), -1)

    def _choose(self, index):
        """A click on the list box: the selection, and the event it sends."""
        if self.lst.GetSelection() == index:
            return
        self.lst.SetSelection(index)
        event = wx.CommandEvent(wx.wxEVT_LISTBOX, self.lst.GetId())
        event.SetEventObject(self.lst)
        event.SetInt(index)
        self.lst.GetEventHandler().ProcessEvent(event)

    def _on_click(self, event):
        self._focus_row(event.GetPosition().y)

    def _on_double(self, event):
        index = self._focus_row(event.GetPosition().y)
        if index < 0:
            return
        if isinstance(self.lst, wx.ListCtrl):
            activated = wx.ListEvent(wx.wxEVT_LIST_ITEM_ACTIVATED, self.lst.GetId())
            activated.SetIndex(index)
        else:
            activated = wx.CommandEvent(wx.wxEVT_LISTBOX_DCLICK, self.lst.GetId())
            activated.SetInt(index)
        activated.SetEventObject(self.lst)
        self.lst.GetEventHandler().ProcessEvent(activated)

    def _on_right(self, event):
        if self._focus_row(event.GetPosition().y) >= 0:
            menu = wx.ContextMenuEvent(wx.wxEVT_CONTEXT_MENU, self.lst.GetId(),
                                       self.ClientToScreen(event.GetPosition()))
            menu.SetEventObject(self.lst)
            self.lst.GetEventHandler().ProcessEvent(menu)

    def _on_motion(self, event):
        event.Skip()
        self._pointer = event.GetPosition().y
        self._name_pointed()

    def _on_leave(self, event):
        event.Skip()
        self._pointer = None
        self._name("")

    def _name_pointed(self):
        """What a screen reader that follows the mouse reads here."""
        if self._pointer is None:
            return
        index = self.hit(self._pointer)
        self._name(self.lst.GetItemText(index) if 0 <= index < self.lst.GetItemCount() else "")

    def _name(self, text):
        if self.GetLabel() != text:
            self.SetLabel(text)

    # -- painting --

    def _on_paint(self, _event):
        dc = wx.AutoBufferedPaintDC(self)
        try:
            self.paint(dc)
        except Exception:
            logging.exception("[wa_views] the bubbles stopped drawing")
            self._failed = True         # the native list shows again
            drawing.call_later(self._place_if_alive)

    def paint(self, dc):
        c = drawing.current_colours()
        dc.SetBackground(wx.Brush(wx.Colour(c.chat)))
        dc.Clear()
        pen = drawing.Pen(dc, self.unit)
        width = self.GetClientSize().width
        focused = self.lst.GetFocusedItem()
        ring = None
        for index, y, _height in self.scroller.rows():
            content, bubble = self._bubble(index)
            top = y + self._gap(index, content.kind)
            draw_bubble(pen, self.fonts, self._line, content, bubble, width, top, c, self.scroller.view)
            if index == focused:
                ring = (bubble_left(content, bubble, width, self.unit), top, bubble)
        if ring is not None:        # last, or the next bubble would cover it
            draw_ring(pen, *ring, c, active=self.lst.HasFocus())
        start, length = self.scroller.thumb()
        if length < 1:
            tall = max(6 * self.unit, self.scroller.view * length)
            pen.box(width - 2 * self.unit, (self.scroller.view - tall) * min(1, start / (1 - length)),
                    1.25 * self.unit, tall, self.unit / 2, fill=c.secondary)
        pen.flush()


def bubble_left(content, bubble, width, unit):
    """One's own messages on the right, the others' on the left, notices in
    the middle."""
    if content.kind == "pill":
        return (width - bubble.width) / 2
    return width - 5 * unit - bubble.width if content.kind == "out" else 5 * unit


def draw_ring(pen, x, y, bubble, c, active):
    u = pen.unit
    pen.box(x - u, y - u, bubble.width + 2 * u, bubble.height + 2 * u, 2.5 * u,
            line=c.accent, thick=max(2, u * 3 // 4) if active else 1)


def draw_bubble(pen, fonts, line, content, bubble, width, y, c, view):
    """Draw it at height *y* of a view *view* tall."""
    u, out = pen.unit, content.kind == "out"
    x = bubble_left(content, bubble, width, u)
    if content.kind == "pill":
        fill, ink, meta = c.pill, c.pill_text, c.pill_text
    else:
        fill = c.out_bubble if out else c.in_bubble
        ink, meta = (c.out_text, c.out_meta) if out else (c.in_text, c.in_meta)
    pen.box(x, y, bubble.width, bubble.height, 2 * u, fill=fill, line=c.outline)
    inner = bubble.width - 4 * u
    for what, lines, top in bubble.blocks:
        if what == "pill":
            pen.font(fonts["meta"], ink)
            for number in lines_in_view(len(lines), y + top, line["meta"], view):
                text = lines[number]
                pen.text(text, x + (bubble.width - pen.size(text)[0]) / 2,
                         y + top + number * line["meta"])
            continue
        name = {"sender": "sender", "body": "body"}.get(what, "meta")
        colour = ink if what in ("body", "quote") else meta
        left = x + 2 * u
        if what == "sender":
            colour = sender_colour(content.sender, c.dark) or ink
        if what == "quote":
            pen.box(left, y + top, max(2, u * 3 // 4), len(lines) * line["meta"], 1,
                    fill=c.accent if c.dark is not None else ink)
            left += 3 * u
        pen.font(fonts[name], colour)
        rtl = reads_right_to_left(getattr(content, what))
        for number in lines_in_view(len(lines), y + top, line[name], view):
            text = lines[number]
            shift = x + 2 * u + inner - pen.size(text)[0] - left if rtl and text else 0
            pen.text(text, left + shift, y + top + number * line[name])
    if bubble.meta:
        pen.font(fonts["meta"], meta)
        right = x + bubble.width - 2 * u - tick_space(content.stage, line["meta"])
        my = y + bubble.height - len(bubble.meta) * line["meta"] - u
        for number, text in enumerate(bubble.meta):
            pen.text(text, right - (pen.size(text)[0] if text else 0), my + number * line["meta"])
        if content.stage:
            drawing.draw_stage(pen, right + u, y + bubble.height - line["meta"] / 2 - u, line["meta"],
                               content.stage, meta, c.read, c.failed)
    if content.reactions:
        pen.font(fonts["meta"], c.pill_text)
        wide, tall = pen.size(content.reactions)
        wide = min(wide, width - 6 * u)
        rx = x + bubble.width - wide - 5 * u if out else x + 2 * u
        rx = max(u, min(rx, width - wide - 4 * u))
        pen.box(rx, y + bubble.height - u, wide + 3 * u, tall + 1.5 * u, (tall + 1.5 * u) / 2,
                fill=c.pill, line=c.outline or c.divider)
        pen.text(content.reactions, rx + 1.5 * u, y + bubble.height - u / 4, wide + 1)
    if content.chosen:
        dot, dx = 5 * u, x - 6.5 * u if out else x + bubble.width + 1.5 * u
        pen.circle(dx, y, dot, fill=c.accent)
        icon = wx.Font(drawing.icon_font(9))
        icon.SetPixelSize(wx.Size(0, int(dot * 0.6)))
        pen.font(icon, c.badge_text)
        pen.middle(drawing.GLYPH_CHECK, dx, y, dot, dot)


def clip_siblings(window):
    """WS_CLIPSIBLINGS on the list: without it, a row it paints again shows
    through the window laid over it."""
    if sys.platform != "win32":
        return
    import ctypes
    user32 = ctypes.WinDLL("user32")
    user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
    style = user32.GetWindowLongW(window.GetHandle(), -16)
    user32.SetWindowLongW(window.GetHandle(), -16, style | 0x04000000)
