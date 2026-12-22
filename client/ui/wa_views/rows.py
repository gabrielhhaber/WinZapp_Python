"""WhatsApp's two-line rows and icon rail, painted by the native lists themselves.

Nothing is laid over the lists: only what WM_PAINT draws is taken over, inside
the rectangles Windows gives each row. Scrolling, the mouse, the scroll bar,
Page Down, the Magnifier and the screen reader all keep working on the real
control, with its real text and geometry.
"""

from __future__ import annotations

import logging

import wx

from ui.wa_views import drawing
from ui.wa_views.avatars import avatars_of
from ui.wa_views.row_data import PANEL_KEYS, active_nav_key, nav_badge, safe_row

NAV_GLYPHS = {
    "conversations": "\uE8BD",
    "archived": "\uE7B8",
    "locked": "\uE72E",
    "calls": drawing.GLYPH_CALLS,
    "settings": "\uE713",
    "communities": drawing.GLYPH_GROUP,
    "channels": "\uE789",
    "contacts": "\uE77B",
    "starred": "\uE734",
}


def row_height(name_height, small_height, unit) -> int:
    """Height of a two-line row: both lines and air, never less than
    WhatsApp's own 72 pixels at 100 %."""
    return max(18 * unit, int(name_height + small_height + 7 * unit))


class ListPainter:
    """Draws the rows of one wx.ListCtrl; subclasses say how one looks."""

    def __init__(self, lst, main_window):
        self.lst = lst
        self.main_window = main_window
        self.hover = -1
        self._height = 0
        self._failed = False
        self.fonts = drawing.fonts_for(main_window)
        self.unit = 4
        lst.Bind(wx.EVT_PAINT, self._on_paint)
        lst.Bind(wx.EVT_ERASE_BACKGROUND, self._on_erase)
        for event in (wx.EVT_SET_FOCUS, wx.EVT_KILL_FOCUS, wx.EVT_SIZE,
                      wx.EVT_LIST_ITEM_FOCUSED, wx.EVT_LIST_ITEM_SELECTED,
                      wx.EVT_LIST_ITEM_DESELECTED):
            lst.Bind(event, self._on_changed)
        lst.Bind(wx.EVT_DPI_CHANGED, self._on_dpi)
        lst.Bind(wx.EVT_MOTION, self._on_motion)
        lst.Bind(wx.EVT_LEAVE_WINDOW, self._on_leave)
        self.apply()

    # -- size --

    def wanted_height(self) -> int:
        raise NotImplementedError

    def apply(self):
        """The colours, the font size or the language changed."""
        self.fonts = drawing.fonts_for(self.main_window)
        self.unit = self.wanted_unit()
        height = self.wanted_height()
        if height != self._height:
            self._height = height
            # An empty image list is what makes the rows of a report list
            # taller; no image is ever put in it.
            self.lst.AssignImageList(wx.ImageList(1, height), wx.IMAGE_LIST_SMALL)
        self.lst.Refresh(False)

    def wanted_unit(self) -> int:
        """Four pixels at 100 %: every size here is counted in it."""
        return max(4, self.lst.FromDIP(4))

    def text_height(self, name) -> int:
        dc = wx.ScreenDC()
        dc.SetFont(self.fonts[name])
        return dc.GetTextExtent("Ág")[1]

    # -- events: every one of them goes on to the native list --

    def _on_dpi(self, event):
        event.Skip()
        drawing.call_later(self._apply_if_alive)

    def _apply_if_alive(self):
        if self.lst:
            self.apply()

    def _on_changed(self, event):
        event.Skip()
        self.lst.Refresh(False)

    def _on_erase(self, event):
        if self._failed:
            event.Skip()

    def _on_motion(self, event):
        event.Skip()
        self._point_at(self.lst.HitTest(event.GetPosition())[0])

    def _on_leave(self, event):
        event.Skip()
        self._point_at(-1)

    def _point_at(self, index):
        if index != self.hover:
            old, self.hover = self.hover, index
            for row in (old, index):
                if 0 <= row < self.lst.GetItemCount():
                    self.lst.RefreshItem(row)

    # -- painting --

    def visible(self):
        """[(index, rect)] of the rows on screen, as Windows places them."""
        count = self.lst.GetItemCount()
        if not count:
            return []
        first = max(0, self.lst.GetTopItem())
        last = min(count, first + self.lst.GetCountPerPage() + 2)
        width = self.lst.GetClientSize().width
        rows = []
        for index in range(first, last):
            rect = self.lst.GetItemRect(index)
            rows.append((index, wx.Rect(0, rect.y, width, rect.height)))
        return rows

    def _on_paint(self, event):
        if self._failed:
            event.Skip()        # Windows draws the list
            return
        dc = wx.BufferedPaintDC(self.lst)
        try:
            self.paint(dc)
        except Exception:
            logging.exception("[wa_views] %s stopped drawing", type(self).__name__)
            self._failed = True
            self.lst.Refresh()

    def paint(self, dc):
        c = drawing.current_colours()
        dc.SetBackground(wx.Brush(wx.Colour(self.background(c))))
        dc.Clear()
        pen = drawing.Pen(dc, self.unit)
        focused = self.lst.GetFocusedItem() if self.lst.HasFocus() else -1
        for index, rect in self.visible():
            self.draw(pen, c, index, rect, index == focused)
        pen.flush()

    def background(self, c):
        return c.panel

    def draw(self, pen, c, index, rect, focused):
        raise NotImplementedError


class RowsPainter(ListPainter):
    """Avatar, name and time, then what happened, its marks and the badge."""

    def __init__(self, lst, main_window, source):
        self.source = source
        super().__init__(lst, main_window)
        store = avatars_of(main_window)
        if store is not None:
            store.add_listener(lambda _jid: self.lst.Refresh(False))

    def wanted_height(self):
        return row_height(self.text_height("name"), self.text_height("small"), self.unit)

    def apply(self):
        self.source.forget()
        super().apply()

    def row(self, index):
        return safe_row(self.source, index, self.lst.GetItemText(index))

    def paint(self, dc):
        super().paint(dc)
        store = avatars_of(self.main_window)
        if store is not None:
            shown = self.visible() if self.lst.IsShownOnScreen() else ()
            rows = [self.row(index) for index, _rect in shown]
            store.show(self, [row.jid for row in rows if row.jid])

    def draw(self, pen, c, index, rect, focused):
        draw_row(pen, self.fonts, self.main_window, self.row(index), rect, c,
                 selected=self.lst.IsSelected(index), hover=index == self.hover, focused=focused)


def draw_row(pen, fonts, main_window, row, rect, c, selected=False, hover=False, focused=False):
    u = pen.unit
    x, y, width, height = rect.x, rect.y, rect.width, rect.height
    if selected or hover:
        pen.box(x, y, width, height, fill=c.selected if selected else c.hover)
    if selected:        # not by the fill alone
        pen.box(x, y + 2, max(3, u * 3 // 4), height - 5, 1,
                fill=c.selected_text if c.dark is None else c.accent)
    text = c.selected_text if selected else c.text
    secondary = c.selected_secondary if selected else c.secondary
    if row.caption:
        pen.font(fonts["caption"], c.selected_text if selected else c.accent_text)
        pen.text(row.caption, x + 5 * u, y + (height - pen.size(row.caption)[1]) / 2, width - 9 * u)
    else:
        _draw_row_body(pen, fonts, main_window, row, rect, c, text, secondary, selected)
    pen.line((x + 5 * u, y + height - 1), (x + width, y + height - 1), colour=c.divider)
    if focused:
        ring = c.selected_text if c.dark is None and selected else c.accent
        pen.box(x + 2, y + 2, width - 5, height - 5, 2 * u, line=ring, thick=max(2, u // 2))


def _draw_row_body(pen, fonts, main_window, row, rect, c, text, secondary, selected):
    u = pen.unit
    x, y, width, height = rect.x, rect.y, rect.width, rect.height
    size = min(12 * u, height - 4 * u)
    ax, ay = x + 3.5 * u, y + (height - size) / 2
    if row.ring:
        # Not seen: a thick coloured ring; seen: a thin grey one.
        unseen = row.ring == "unseen"
        pen.circle(ax - u, ay - u, size + 2 * u, line=(c.accent if not (selected and c.dark is None) else text)
                   if unseen else secondary, thick=max(3, u * 3 // 4) if unseen else 1)
    drawing.draw_avatar(pen, fonts, main_window, row, ax, ay, size, c)
    if row.chosen or row.mine:
        dot = 5 * u
        dx, dy = ax + size - dot + u, ay + size - dot + u
        pen.circle(dx, dy, dot, fill=c.accent, line=c.panel, thick=2)
        if row.chosen:
            font = wx.Font(drawing.icon_font(9))
            font.SetPixelSize(wx.Size(0, int(dot * 0.6)))
            pen.font(font, c.badge_text)
            pen.middle(drawing.GLYPH_CHECK, dx, dy, dot, dot)
        else:
            pen.line((dx + dot / 2, dy + u), (dx + dot / 2, dy + dot - u), colour=c.badge_text, thick=2)
            pen.line((dx + u, dy + dot / 2), (dx + dot - u, dy + dot / 2), colour=c.badge_text, thick=2)

    left, right = ax + size + 3.5 * u, x + width - 4 * u
    pen.font(fonts["name"], text)
    name_height = pen.size("Ág")[1]
    pen.font(fonts["small"], secondary)
    small_height = pen.size("Ág")[1]
    top = y + (height - name_height - small_height - u) / 2
    below = top + name_height + u

    # First line: the name, and the time at the right.
    time_width = 0
    if row.time:
        strong = row.unread and not selected
        pen.font(fonts["small"], c.accent_text if strong else secondary)
        time_width = pen.size(row.time)[0]
        pen.text(row.time, right - time_width, top + (name_height - small_height) / 2)
    pen.font(fonts["name"], c.missed if row.missed and not selected else text)
    pen.text(row.title, left, top, right - left - time_width - 2 * u)

    # Second line, from the right: the badge and the marks, then the text.
    middle = below + small_height / 2
    edge = right
    if row.unread:
        plain = secondary if selected and c.dark is None else None
        edge = drawing.draw_badge(pen, fonts, row.unread, right, middle, c, plain) - 1.5 * u
    icon = wx.Font(drawing.icon_font(9))
    icon.SetPixelSize(wx.Size(0, small_height))
    for mark in reversed(row.marks):
        pen.font(icon, secondary)
        glyph = drawing.MARK_GLYPHS[mark]
        edge -= pen.size(glyph)[0]
        pen.text(glyph, edge, below)
        edge -= u
    start = left
    if row.call:
        pen.font(icon, c.missed if row.missed and not selected else secondary)
        pen.text(drawing.GLYPH_CALLS, start, below)
        start += pen.size(drawing.GLYPH_CALLS)[0] + 1.5 * u
    if row.stage:
        pen.font(fonts["small"], secondary)
        start += drawing.draw_stage(pen, start, middle, small_height, row.stage, secondary,
                                    secondary if selected else c.accent_text if c.dark is None else c.read,
                                    secondary if selected else c.missed)
    pen.font(fonts["small"], secondary)
    pen.text(row.subtitle, start, below, edge - start)


class NavPainter(ListPainter):
    """WhatsApp's icon rail. The entries keep their order and their names; the
    name shows as a tooltip, and one click opens an entry."""

    def __init__(self, nav_panel):
        self.nav_panel = nav_panel
        super().__init__(nav_panel.nav_list, nav_panel.main_window)
        self.lst.Bind(wx.EVT_LEFT_DOWN, self._on_left_down)
        for attribute, _key in PANEL_KEYS:
            panel = getattr(self.main_window, attribute, None)
            if panel is not None:       # Alt+6 opens the calls: another entry is active
                panel.Bind(wx.EVT_SHOW, self._on_panel)

    def _on_panel(self, event):
        event.Skip()
        if self.lst:
            self.lst.Refresh(False)

    def wanted_unit(self):
        # Nothing but icons here: they grow with the font, as far as the
        # rail does (whatsapp_layout.grown()).
        return round(super().wanted_unit() * min(150, max(100, self.fonts.percent)) / 100)

    def wanted_height(self):
        return 14 * self.unit

    def background(self, c):
        return c.rail

    def key(self, index):
        keys = self.nav_panel._nav_keys
        return keys[index] if 0 <= index < len(keys) else ""

    def _point_at(self, index):
        if index != self.hover:
            tip = self.lst.GetItemText(index) if 0 <= index < self.lst.GetItemCount() else ""
            self.lst.SetToolTip(tip or None)
        super()._point_at(index)

    def _on_left_down(self, event):
        index = self.lst.HitTest(event.GetPosition())[0]
        event.Skip()
        if index >= 0:
            # The native list waits inside this message until the button goes
            # up, and keeps that event for itself.
            drawing.call_later(self._clicked, index)

    def _clicked(self, index):
        if not self.lst:
            return
        where = self.lst.ScreenToClient(wx.GetMousePosition())
        if self.lst.HitTest(where)[0] == index:
            self.nav_panel.on_nav_item_selected(_Entry(index))

    def _active(self):
        def shown(attribute):
            panel = getattr(self.main_window, attribute, None)
            return bool(panel) and panel.IsShown()
        return active_nav_key(shown)

    def paint(self, dc):
        self._active_key = self._active()
        super().paint(dc)

    def draw(self, pen, c, index, rect, focused):
        draw_nav_entry(pen, self.fonts, c, self.key(index), rect,
                       nav_badge(self.main_window, self.key(index)),
                       active=self.key(index) == self._active_key,
                       hover=index == self.hover, focused=focused)


class _Entry:
    """What on_nav_item_selected() reads of an event."""

    def __init__(self, index):
        self._index = index

    def GetIndex(self):
        return self._index


def draw_nav_entry(pen, fonts, c, key, rect, badge, active=False, hover=False, focused=False):
    u = pen.unit
    cx, cy = rect.x + rect.width / 2, rect.y + rect.height / 2
    if active or hover:
        pen.box(cx - 5 * u, cy - 5 * u, 10 * u, 10 * u, 5 * u, fill=c.selected if active else c.hover)
    if active:      # not by the fill alone
        pen.box(rect.x + 1, cy - 3 * u, max(3, u * 3 // 4), 6 * u, 1,
                fill=c.accent)
    ink = c.selected_text if active else c.secondary
    glyph = NAV_GLYPHS.get(key)
    if glyph:
        font = wx.Font(drawing.icon_font(15))
        font.SetPixelSize(wx.Size(0, 5 * u))
        pen.font(font, ink)
        pen.middle(glyph, rect.x, rect.y, rect.width, rect.height)
    elif key == "status":
        pen.circle(cx - 2.5 * u, cy - 2.5 * u, 5 * u, line=ink, thick=2)
        pen.circle(cx - u, cy - u, 2 * u, fill=ink)
    if focused:
        pen.box(cx - 5.5 * u, cy - 5.5 * u, 11 * u, 11 * u, 5.5 * u, line=c.accent, thick=max(2, u // 2))
    if badge:
        pen.font(fonts["badge"], c.badge_text)
        half = (pen.size("0")[1] + u) / 2
        drawing.draw_badge(pen, fonts, badge, rect.x + rect.width - u / 2,
                           max(rect.y + half + 1, cy - 3.5 * u), c, halo=c.rail)
