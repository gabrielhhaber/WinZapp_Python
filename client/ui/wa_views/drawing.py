"""Fonts and shapes shared by the drawn rows and the message bubbles."""

from __future__ import annotations

import wx

from core import font_scale
from ui.theme import icon_font
from ui.wa_views import colours as palette
from ui.wa_views.avatars import avatars_of
from ui.wa_views.bubble_layout import tame, tick_space
from ui.wa_views.row_data import badge_text, initials

GLYPH_CALLS = "\uE717"
GLYPH_GROUP = "\uE716"
GLYPH_CHECK = "\uE73E"
MARK_GLYPHS = {"archived": "\uE7B8", "pinned": "\uE718", "muted": "\uE74F", "blocked": "\uE733"}


def call_later(function, *args):
    """wx.CallAfter(), or nothing once the application is ending: its windows
    still send events while they are being destroyed."""
    if wx.GetApp() is not None:
        wx.CallAfter(function, *args)


def current_colours() -> palette.Colours:
    from ui import theme
    active = theme.palette_for(theme.current_theme())
    if active is not None:
        return palette.DARK if active.dark else palette.LIGHT

    def get(key):
        return wx.SystemSettings.GetColour(key).GetAsString(wx.C2S_HTML_SYNTAX)
    return palette.system_colours(
        get(wx.SYS_COLOUR_WINDOW), get(wx.SYS_COLOUR_WINDOWTEXT), get(wx.SYS_COLOUR_BTNFACE),
        get(wx.SYS_COLOUR_BTNTEXT), get(wx.SYS_COLOUR_HIGHLIGHT), get(wx.SYS_COLOUR_HIGHLIGHTTEXT))


class Fonts:
    """The fonts of the drawn parts, at the size chosen in Settings."""

    #: name -> (points at 100 %, bold)
    SIZES = {"name": (11.5, False), "small": (9.5, False), "caption": (9.5, True),
             "badge": (8, True), "body": (11, False), "meta": (8.5, False), "sender": (9.5, True)}

    def __init__(self, percent=100):
        self.percent = percent
        self._made = {}

    def __getitem__(self, name) -> wx.Font:
        font = self._made.get(name)
        if font is None:
            points, bold = self.SIZES[name]
            font = wx.Font(wx.SystemSettings.GetFont(wx.SYS_DEFAULT_GUI_FONT))
            font.SetFractionalPointSize(font_scale.scaled_point_size(points, self.percent))
            font.SetWeight(wx.FONTWEIGHT_BOLD if bold else wx.FONTWEIGHT_NORMAL)
            self._made[name] = font
        return font

    def points(self, size) -> int:
        return max(1, round(font_scale.scaled_point_size(size, self.percent)))


def fonts_for(main_window) -> Fonts:
    return Fonts(font_scale.scale_of(getattr(main_window, "settings", None)))


class Pen:
    """Shapes through a GraphicsContext (smooth edges), text through the plain
    DC: GDI+ has no font fallback, so emoji and flags in names and messages
    came out as empty boxes, while GDI text falls back as the native lists do."""

    def __init__(self, dc, unit=4):
        self.dc = dc
        self.gc = wx.GraphicsContext.Create(dc)
        self.unit = unit
        dc.SetBackgroundMode(wx.TRANSPARENT)

    def font(self, font, colour):
        self.dc.SetFont(font)
        self.dc.SetTextForeground(wx.Colour(colour))

    def size(self, text):
        return self.dc.GetTextExtent(text or " ")

    def text(self, text, x, y, width=None):
        """Write *text*; with *width*, cut to it with an ellipsis."""
        if width is not None:
            if width <= 0:
                return
            text = wx.Control.Ellipsize(tame(text[:500]), self.dc, wx.ELLIPSIZE_END, int(width))
        self.gc.Flush()
        self.dc.DrawText(text, int(round(x)), int(round(y)))

    def box(self, x, y, width, height, radius=0, fill=None, line=None, thick=1):
        self.gc.SetBrush(wx.Brush(wx.Colour(fill)) if fill else wx.TRANSPARENT_BRUSH)
        self.gc.SetPen(wx.Pen(wx.Colour(line), thick) if line else wx.TRANSPARENT_PEN)
        self.gc.DrawRoundedRectangle(x, y, width, height, radius)

    def circle(self, x, y, size, fill=None, line=None, thick=1):
        self.gc.SetBrush(wx.Brush(wx.Colour(fill)) if fill else wx.TRANSPARENT_BRUSH)
        self.gc.SetPen(wx.Pen(wx.Colour(line), thick) if line else wx.TRANSPARENT_PEN)
        self.gc.DrawEllipse(x, y, size, size)

    def line(self, *points, colour, thick=1):
        self.gc.SetPen(wx.Pen(wx.Colour(colour), thick))
        self.gc.StrokeLines([wx.Point2D(*point) for point in points])

    def middle(self, text, x, y, width, height):
        text_width, text_height = self.size(text)
        self.text(text, x + (width - text_width) / 2, y + (height - text_height) / 2)

    def flush(self):
        self.gc.Flush()


def draw_badge(pen, fonts, count, right, middle, c, colour=None, halo=None):
    """A count in a pill that ends at *right*; returns where it starts.
    *halo* is a colour around it, to set it apart from an icon under it."""
    text = badge_text(count)
    pen.font(fonts["badge"], colour or c.badge_text)
    width, height = pen.size(text)
    box_height = height + pen.unit
    box_width = max(box_height, width + 2 * pen.unit)
    fill = c.accent if colour is None else None
    if halo:
        pen.box(right - box_width - 2, middle - box_height / 2 - 2, box_width + 4, box_height + 4,
                box_height / 2 + 2, fill=halo)
    pen.box(right - box_width, middle - box_height / 2, box_width, box_height, box_height / 2,
            fill=fill, line=colour)
    pen.middle(text, right - box_width, middle - box_height / 2, box_width, box_height)
    return right - box_width


def draw_avatar(pen, fonts, main_window, row, x, y, size, c):
    """The profile picture, or initials (a group icon for a group)."""
    store = avatars_of(main_window)
    bitmap = store.bitmap(row.jid, size) if store is not None and row.jid else None
    if bitmap is not None and bitmap.IsOk():
        pen.gc.DrawBitmap(bitmap, x, y, size, size)
        return
    if c.dark is None:
        ink = c.text
        pen.circle(x + 1, y + 1, size - 2, fill=c.panel, line=ink, thick=1)
    else:
        ink = "#FFFFFF"
        pen.circle(x, y, size, fill=palette.avatar_colour(row.jid or row.title))
    letters = "" if row.group else initials(row.title)
    if letters:
        font = wx.Font(fonts["caption"])
        font.SetPixelSize(wx.Size(0, max(8, int(size * 0.4))))
        pen.font(font, ink)
    else:
        font = wx.Font(icon_font(max(8, fonts.points(14))))
        font.SetPixelSize(wx.Size(0, max(8, int(size * 0.45))))
        pen.font(font, ink)
        letters = GLYPH_GROUP if row.group else "\uE77B"
    pen.middle(letters, x, y, size, size)


def draw_stage(pen, x, middle, line_height, stage, colour, read, failed):
    """What became of a sent message: a clock, one tick, two ticks, two thick
    coloured ticks; "!" for one that failed and "?" for one not confirmed.
    The shapes differ as well as the colours, and grow with the text beside
    them. Returns the space taken."""
    u = line_height / 3.8
    space = tick_space(stage, line_height)
    if stage == "pending":
        size = 2.6 * u
        pen.circle(x, middle - size / 2, size, line=colour)
        pen.line((x + size / 2, middle - size / 4), (x + size / 2, middle),
                 (x + size * 0.7, middle), colour=colour)
        return space
    if stage in ("failed", "unconfirmed", "delete_pending", "delete_requested"):
        ink = failed if stage == "failed" else colour
        size = 3 * u
        pen.circle(x, middle - size / 2, size, line=ink, thick=max(1, int(u / 3)))
        pen.dc.SetTextForeground(wx.Colour(ink))
        font = pen.dc.GetFont()
        font.SetPixelSize(wx.Size(0, int(size * 0.85)))
        font.SetWeight(wx.FONTWEIGHT_BOLD)
        pen.dc.SetFont(font)
        pen.middle("!" if stage == "failed" else "?", x, middle - size / 2, size, size)
        return space
    seen = stage in ("read", "played")
    ink, thick = (read, max(2, round(u * 0.65))) if seen else (colour, max(1, round(u * 0.35)))

    def tick(left):
        pen.line((left, middle), (left + 0.8 * u, middle + 0.8 * u),
                 (left + 2.4 * u, middle - u), colour=ink, thick=thick)
    tick(x)
    if stage != "sent":
        tick(x + 1.4 * u)
    return space
