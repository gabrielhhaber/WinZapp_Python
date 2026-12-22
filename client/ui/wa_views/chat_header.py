"""The open chat's name bar: the conversation-data button, drawn.

Only its painting changes: it is the same button, with the same name, note and
shortcut for the screen reader.
"""

from __future__ import annotations

import logging

import wx

from ui.wa_views import drawing
from ui.wa_views.avatars import avatars_of
from ui.wa_views.row_data import Row


def header_texts(name, note, label):
    """(title, subtitle): the chat's name, and what the note adds to it
    (participants, phone...); the button's own label ("Group info") when the
    note adds nothing."""
    name, note, label = ((text or "").strip() for text in (name, note, label))
    if not name:
        return note or label, ""
    rest = note[len(name):] if note.startswith(name) else note
    if note.startswith(name) and rest[:1].isalnum():
        rest = note         # "Ana" is only how "Anabela, online" begins
    return name, rest.strip(" ,;:-\u2014") or label


class ChatHeader:
    def __init__(self, panel, button):
        self.panel = panel
        self.button = button
        self._failed = False
        button.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        button.Bind(wx.EVT_PAINT, self._on_paint)
        for event in (wx.EVT_SET_FOCUS, wx.EVT_KILL_FOCUS, wx.EVT_SIZE,
                      wx.EVT_ENTER_WINDOW, wx.EVT_LEAVE_WINDOW):
            button.Bind(event, self._on_changed)
        store = avatars_of(panel.main_window)
        if store is not None:
            store.add_listener(lambda _jid: self.button.Refresh())
        self.apply()

    def apply(self):
        """The colours, the font size or the language changed."""
        self.fonts = drawing.fonts_for(self.panel.main_window)
        self.unit = max(4, self.button.FromDIP(4))
        dc = wx.ScreenDC()
        lines = 0
        for name in ("name", "small"):
            dc.SetFont(self.fonts[name])
            lines += dc.GetTextExtent("Ág")[1]
        self.button.SetMinSize((40 * self.unit, max(16 * self.unit, lines + 5 * self.unit)))
        self.button.Refresh()

    def _on_changed(self, event):
        event.Skip()
        self.button.Refresh()

    def row(self) -> Row:
        chat = getattr(self.panel, "conversation", None) or {}
        name = getattr(self.panel, "conversation_name", "") if chat else ""
        title, subtitle = header_texts(name, self.button.GetNote(), self.button.GetMainLabel())
        jid = chat.get("remoteJid", "") or ""
        return Row(title=title, subtitle=subtitle, jid=jid, group=jid.endswith("@g.us"),
                   private=bool(jid) and self.panel.main_window.is_chat_locked(jid))

    def _on_paint(self, event):
        if self._failed:
            event.Skip()        # Windows draws the button
            return
        dc = wx.AutoBufferedPaintDC(self.button)
        try:
            self.paint(dc)
        except Exception:
            logging.exception("[wa_views] the chat header stopped drawing")
            self._failed = True
            self.button.Refresh()

    def paint(self, dc):
        c = drawing.current_colours()
        dc.SetBackground(wx.Brush(wx.Colour(c.rail)))
        dc.Clear()
        row = self.row()
        store = avatars_of(self.panel.main_window)
        if store is not None:
            store.show(self, [(row.jid, row.private)] if row.jid and self.button.IsShownOnScreen() else [])
        pen = drawing.Pen(dc, self.unit)
        width, height = self.button.GetClientSize()
        draw_header(pen, self.fonts, self.panel.main_window, row, width, height, c,
                    focused=self.button.HasFocus())
        pen.flush()


def draw_header(pen, fonts, main_window, row, width, height, c, focused=False):
    u = pen.unit
    size = 11 * u
    drawing.draw_avatar(pen, fonts, main_window, row, 3 * u, (height - size) / 2, size, c)
    left = 3 * u + size + 3.5 * u
    room = width - left - 3 * u
    pen.font(fonts["small"], c.secondary)
    small = pen.size("Ág")[1] if row.subtitle else 0
    pen.font(fonts["name"], c.text)
    top = (height - pen.size("Ág")[1] - small) / 2
    pen.text(row.title, left, top, room)
    if row.subtitle:
        below = top + pen.size("Ág")[1]
        pen.font(fonts["small"], c.secondary)
        pen.text(row.subtitle, left, below, room)
    if focused:
        pen.box(1, 1, width - 3, height - 3, 1.5 * u, line=c.accent, thick=max(2, u // 2))
