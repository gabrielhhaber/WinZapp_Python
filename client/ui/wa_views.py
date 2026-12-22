"""WhatsApp-looking views drawn over WinZapp's native lists.

Each view here is a plain window laid exactly over a native control (the
navigation list, the chat list, the message list, the chat filter) and drawn
the way WhatsApp draws that part of its window: an icon rail, two-line chat
rows with avatars and unread badges, message bubbles, filter chips.

The native controls stay where they are, underneath, and keep the keyboard
focus: Tab, arrows, shortcuts, NVDA/JAWS and the Magnifier all keep talking
to the same list as before. A view never takes the focus; it only mirrors
what the control under it holds (rows, focused row, selection) and turns
mouse clicks into the control's own selection, activation and context-menu
events.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import logging
import sys

import wx

ICON_FACES = ("Segoe Fluent Icons", "Segoe MDL2 Assets")

# Segoe MDL2 / Fluent glyphs.
GLYPH_CHATS = "\uE8BD"
GLYPH_ARCHIVE = "\uE7B8"
GLYPH_LOCK = "\uE72E"
GLYPH_CALLS = "\uE717"
GLYPH_SETTINGS = "\uE713"
GLYPH_GROUP = "\uE716"
GLYPH_PERSON = "\uE77B"

NAV_GLYPHS = {
    "conversations": GLYPH_CHATS,
    "archived": GLYPH_ARCHIVE,
    "locked": GLYPH_LOCK,
    "calls": GLYPH_CALLS,
    "settings": GLYPH_SETTINGS,
    "status": None,  # drawn: a dashed ring, like WhatsApp's
    "communities": GLYPH_GROUP,
    "channels": "\uE789",   # megaphone
    "contacts": GLYPH_PERSON,
    "starred": "\uE734",    # star
}

SENDER_COLOURS = ("#00A884", "#53BDEB", "#FFB02E", "#A5B337", "#E26AB6",
                  "#7F66FF", "#25D366", "#FC9775", "#06CF9C", "#FF7EB6")
AVATAR_COLOURS = ("#6A7175", "#00A884", "#53BDEB", "#FFB02E", "#A5B337",
                  "#E26AB6", "#7F66FF", "#25D366", "#FC9775", "#06CF9C")


# ── Colours ──────────────────────────────────────────────────────────────────

class Colours:
    """WhatsApp's colours for the current theme ("system" follows Windows)."""

    def __init__(self, dark):
        self.dark = dark
        if dark is True:
            self.rail = "#202C33"
            self.panel = "#111B21"
            self.chat_bg = "#0B141A"
            self.row_hover = "#202C33"
            self.row_selected = "#2A3942"
            self.text = "#E9EDEF"
            self.secondary = "#8696A0"
            self.accent = "#00A884"
            self.badge_text = "#111B21"
            self.out_bubble = "#005C4B"
            self.in_bubble = "#202C33"
            self.bubble_text = "#E9EDEF"
            self.meta = "#8696A0"
            self.read_tick = "#53BDEB"
            self.pill = "#182229"
            self.chip = "#202C33"
            self.chip_on = "#0A332C"
            self.chip_on_text = "#00A884"
            self.divider = "#222D34"
        elif dark is False:
            self.rail = "#F0F2F5"
            self.panel = "#FFFFFF"
            self.chat_bg = "#EFEAE2"
            self.row_hover = "#F5F6F6"
            self.row_selected = "#F0F2F5"
            self.text = "#111B21"
            self.secondary = "#667781"
            self.accent = "#008069"
            self.badge_text = "#FFFFFF"
            self.out_bubble = "#D9FDD3"
            self.in_bubble = "#FFFFFF"
            self.bubble_text = "#111B21"
            self.meta = "#667781"
            self.read_tick = "#53BDEB"
            self.pill = "#FFFFFF"
            self.chip = "#F0F2F5"
            self.chip_on = "#E7FCE3"
            self.chip_on_text = "#008069"
            self.divider = "#E9EDEF"
        else:
            get = lambda key: wx.SystemSettings.GetColour(key).GetAsString(wx.C2S_HTML_SYNTAX)
            window, text = get(wx.SYS_COLOUR_WINDOW), get(wx.SYS_COLOUR_WINDOWTEXT)
            face, grey = get(wx.SYS_COLOUR_BTNFACE), get(wx.SYS_COLOUR_GRAYTEXT)
            hilite = get(wx.SYS_COLOUR_HIGHLIGHT)
            self.rail = face
            self.panel = window
            self.chat_bg = face
            self.row_hover = face
            self.row_selected = face
            self.text = text
            self.secondary = grey
            self.accent = hilite
            self.badge_text = get(wx.SYS_COLOUR_HIGHLIGHTTEXT)
            self.out_bubble = "#D9FDD3"
            self.in_bubble = window
            self.bubble_text = "#111B21"
            self.meta = grey
            self.read_tick = "#2F8FD8"
            self.pill = window
            self.chip = face
            self.chip_on = hilite
            self.chip_on_text = self.badge_text
            self.divider = face


def current_colours() -> Colours:
    from ui import theme
    palette = theme.palette_for(theme.current_theme())
    return Colours(None if palette is None else palette.dark)


# ── Pure helpers (tested directly) ───────────────────────────────────────────

def initials(name: str) -> str:
    """Up to two letters for an avatar: 'Ana Silva' -> 'AS'."""
    words = [w for w in "".join(c if c.isalnum() or c.isspace() else " " for c in name or "").split() if w]
    if not words:
        return ""
    if len(words) == 1:
        return words[0][0].upper()
    return (words[0][0] + words[1][0]).upper()


def avatar_colour(key: str) -> str:
    digest = hashlib.md5((key or "").encode("utf-8")).digest()
    return AVATAR_COLOURS[digest[0] % len(AVATAR_COLOURS)]


def sender_colour(key: str) -> str:
    digest = hashlib.md5((key or "").encode("utf-8")).digest()
    return SENDER_COLOURS[digest[0] % len(SENDER_COLOURS)]


def short_time(time_str: str) -> str:
    """The chat list shows only the date for older chats, as WhatsApp does:
    '11/16/2026 08:13 PM' -> '11/16/2026'; '20:13' stays."""
    time_str = (time_str or "").strip()
    if not time_str:
        return ""
    first = time_str.split(" ")[0]
    if any(sep in first for sep in ("/", ".", "-")) and any(ch.isdigit() for ch in first):
        return first
    return time_str


def tick_level(msg) -> int:
    """0 pending (clock), 1 sent, 2 delivered, 3 read; -1 failed."""
    if not isinstance(msg, dict):
        return 1
    if msg.get("_send_failed"):
        return -1
    if msg.get("_local_pending") or msg.get("_awaiting_sent_ack"):
        return 0
    level = 1
    names = {"SERVER_ACK": 1, "DELIVERY_ACK": 2, "READ": 3, "PLAYED": 3}
    numbers = {2: 1, 3: 2, 4: 3, 5: 3}
    values = []
    for update in msg.get("MessageUpdate") or []:
        if isinstance(update, dict):
            values.append(update.get("status"))
    values.append(msg.get("status"))
    for value in values:
        if value is None:
            continue
        text = str(value).upper()
        if text in names:
            level = max(level, names[text])
        elif text.isdigit():
            level = max(level, numbers.get(int(text), 1))
    ack = msg.get("ack")
    if isinstance(ack, int):
        level = max(level, {1: 1, 2: 2, 3: 3, 4: 3}.get(ack, 1))
    return level


def wrap_text(text: str, width: int, measure) -> "list[str]":
    """Greedy word wrap; `measure(s)` returns the pixel width of s.
    Words longer than a line are broken by characters."""
    lines = []
    for paragraph in (text or "").split("\n"):
        line = ""
        for word in paragraph.split(" "):
            candidate = word if not line else f"{line} {word}"
            if measure(candidate) <= width:
                line = candidate
                continue
            if line:
                lines.append(line)
            line = ""
            while word and measure(word) > width:
                cut = len(word)
                while cut > 1 and measure(word[:cut]) > width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            line = word
        lines.append(line)
    return lines or [""]


# ── Base: a non-focusable window laid over a native control ──────────────────

def _icon_font(size: int) -> wx.Font:
    for face in ICON_FACES:
        font = wx.Font(size, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                       wx.FONTWEIGHT_NORMAL, faceName=face)
        if font.IsOk() and font.GetFaceName() == face:
            return font
    return wx.Font(size, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL)


def _font(base: wx.Font, size: float, bold=False) -> wx.Font:
    font = wx.Font(base)
    font.SetFractionalPointSize(size)
    font.SetWeight(wx.FONTWEIGHT_BOLD if bold else wx.FONTWEIGHT_NORMAL)
    return font


_WARNED = set()


def _warn_once(where):
    """Log a view's first failure in full (a broken paint would otherwise
    fail silently 5 times a second), and nothing after that."""
    if where not in _WARNED:
        _WARNED.add(where)
        logging.warning("[wa_views] %s failed", where, exc_info=True)


class TextViaDC:
    """A GraphicsContext whose text goes through the plain DC instead.

    GDI+ has no font fallback, so emoji and flags in names and messages came
    out as empty boxes; GDI text falls back to Segoe UI Emoji the way the
    native lists do. Shapes still use the GraphicsContext (antialiased)."""

    def __init__(self, gc, dc):
        self._gc = gc
        self._dc = dc
        dc.SetBackgroundMode(wx.TRANSPARENT)

    def __getattr__(self, name):
        return getattr(self._gc, name)

    def SetFont(self, font, colour=wx.BLACK):
        self._dc.SetFont(font)
        self._dc.SetTextForeground(colour)

    def GetTextExtent(self, text):
        return self._dc.GetTextExtent(text or "")

    def DrawText(self, text, x, y):
        self._gc.Flush()
        self._dc.DrawText(text, int(round(x)), int(round(y)))


def _context(dc):
    return TextViaDC(wx.GraphicsContext.Create(dc), dc)


class Overlay(wx.Window):
    """Covers `cover` (a sibling or the control itself) and mirrors `target`."""

    POLL_MS = 200

    def __init__(self, target, cover=None):
        self.target = target
        self.cover = cover or target
        super().__init__(self.cover.GetParent(), style=wx.BORDER_NONE | wx.FULL_REPAINT_ON_RESIZE)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetCanFocus(False)
        self._hover = -1
        self._signature = None
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_SET_FOCUS, self._give_focus_back)
        self.Bind(wx.EVT_MOTION, self._on_motion)
        self.Bind(wx.EVT_LEAVE_WINDOW, self._on_leave)
        self.cover.Bind(wx.EVT_SIZE, self._on_cover_moved)
        self.cover.Bind(wx.EVT_MOVE, self._on_cover_moved)
        self._timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._on_poll, self._timer)
        self._timer.Start(self.POLL_MS)
        wx.CallAfter(self.sync_position)
        wx.CallAfter(clip_siblings, self.GetParent())

    def AcceptsFocus(self):
        return False

    def AcceptsFocusFromKeyboard(self):
        return False

    def _give_focus_back(self, _event):
        if self.target:
            self.target.SetFocus()

    def _on_cover_moved(self, event):
        event.Skip()
        wx.CallAfter(self.sync_position)

    def sync_position(self):
        if not self or not self.cover:
            return
        shown = self.cover.IsShown()
        if shown != self.IsShown():
            self.Show(shown)
        if shown:
            rect = self.cover.GetRect()
            if self.GetRect() != rect:
                self.SetSize(rect)
            self.Raise()

    def _on_poll(self, _event):
        try:
            if not self.cover:
                self._timer.Stop()
                return
            self.sync_position()
            if not self.IsShownOnScreen():
                return
            signature = self.signature()
            if signature != self._signature:
                self._signature = signature
                self.on_content_changed()
                self.Refresh(False)
        except RuntimeError:
            self._timer.Stop()
        except Exception:
            _warn_once(type(self).__name__ + ".poll")

    # Subclasses
    def signature(self):
        return None

    def on_content_changed(self):
        pass

    def hit(self, _pos) -> int:
        return -1

    def draw(self, _gc, _dc, _colours):
        pass

    def _on_motion(self, event):
        index = self.hit(event.GetPosition())
        if index != self._hover:
            self._hover = index
            self.Refresh(False)
        event.Skip()

    def _on_leave(self, event):
        if self._hover != -1:
            self._hover = -1
            self.Refresh(False)
        event.Skip()

    def _on_paint(self, _event):
        dc = wx.AutoBufferedPaintDC(self)
        colours = current_colours()
        try:
            gc = _context(dc)
            self.draw(gc, dc, colours)
        except Exception:
            _warn_once(type(self).__name__ + ".paint")

    # Shared drawing helpers
    @staticmethod
    def text_size(gc, text):
        width, height = gc.GetTextExtent(text or " ")
        return width, height

    @staticmethod
    def ellipsize(gc, text, width):
        if gc.GetTextExtent(text)[0] <= width:
            return text
        ellipsis = "…"
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if gc.GetTextExtent(text[:mid] + ellipsis)[0] <= width:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo] + ellipsis


def clip_siblings(parent):
    """Give every child of `parent` WS_CLIPSIBLINGS. wx does not set it by
    default, so a native list repainting itself (after a panel switch, a
    new row) drew over the view laid on top of it until the view repainted:
    the icon rail vanished under the old navigation list."""
    if sys.platform != "win32" or not parent:
        return
    import ctypes
    user32 = ctypes.windll.user32
    user32.GetWindow.restype = ctypes.c_void_p
    user32.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
    child = user32.GetWindow(parent.GetHandle(), 5)  # GW_CHILD
    while child:
        style = user32.GetWindowLongW(child, -16)
        if not style & 0x04000000:  # WS_CLIPSIBLINGS
            user32.SetWindowLongW(child, -16, style | 0x04000000)
        child = user32.GetWindow(child, 2)  # GW_HWNDNEXT


def _list_activate(lst, index):
    event = wx.ListEvent(wx.wxEVT_LIST_ITEM_ACTIVATED, lst.GetId())
    event.SetEventObject(lst)
    try:
        event.SetIndex(index)
    except AttributeError:
        event.m_itemIndex = index
    lst.GetEventHandler().ProcessEvent(event)


def _list_focus_row(lst, index):
    if index < 0 or index >= lst.GetItemCount():
        return
    lst.SetFocus()
    if lst.GetFocusedItem() != index:
        lst.Focus(index)
    if not lst.IsSelected(index):
        lst.Select(index)
    lst.EnsureVisible(index)


def _list_context_menu(lst, screen_pos):
    event = wx.ContextMenuEvent(wx.wxEVT_CONTEXT_MENU, lst.GetId(), screen_pos)
    event.SetEventObject(lst)
    lst.GetEventHandler().ProcessEvent(event)


# ── Navigation rail ──────────────────────────────────────────────────────────

class NavRail(Overlay):
    """WhatsApp's icon strip on the far left, over the navigation list."""

    SLOT = 56

    def __init__(self, nav_panel):
        self.nav_panel = nav_panel
        super().__init__(nav_panel.nav_list, cover=nav_panel)
        self.Bind(wx.EVT_LEFT_UP, self._on_click)

    def _keys(self):
        return list(getattr(self.nav_panel, "_nav_keys", []))

    def _slots(self):
        """[(index, rect)]: everything at the top, settings at the bottom."""
        keys = self._keys()
        width, height = self.GetClientSize()
        slots, y = [], 10
        for index, key in enumerate(keys):
            if key == "settings":
                continue
            slots.append((index, wx.Rect(0, y, width, self.SLOT)))
            y += self.SLOT
        if "settings" in keys:
            slots.append((keys.index("settings"), wx.Rect(0, height - self.SLOT - 10, width, self.SLOT)))
        return slots

    def signature(self):
        lst = self.target
        texts = tuple(lst.GetItemText(i) for i in range(lst.GetItemCount()))
        mw = self.nav_panel.main_window
        return (texts, active_nav_index(mw, self._keys(), lst.GetFirstSelected()), lst.GetFocusedItem(),
                wx.Window.FindFocus() is lst, _main_unread(mw))

    def hit(self, pos):
        for index, rect in self._slots():
            if rect.Contains(pos):
                return index
        return -1

    def _on_click(self, event):
        index = self.hit(event.GetPosition())
        if index < 0:
            return
        lst = self.target
        _list_focus_row(lst, index)

        class _E:
            def GetIndex(self):
                return index
        self.nav_panel.on_nav_item_selected(_E())

    def draw(self, gc, dc, c):
        width, height = self.GetClientSize()
        dc.SetBackground(wx.Brush(wx.Colour(c.rail)))
        dc.Clear()
        lst = self.target
        keys = self._keys()
        selected = active_nav_index(self.nav_panel.main_window, keys, lst.GetFirstSelected())
        focused = lst.GetFocusedItem() if wx.Window.FindFocus() is lst else -1
        icon_font = _icon_font(15)
        for index, rect in self._slots():
            key = keys[index] if index < len(keys) else ""
            cx, cy = rect.x + rect.width / 2, rect.y + rect.height / 2
            if index == selected or index == self._hover:
                gc.SetBrush(wx.Brush(wx.Colour(c.row_selected if index == selected else c.row_hover)))
                gc.SetPen(wx.TRANSPARENT_PEN)
                gc.DrawEllipse(cx - 20, cy - 20, 40, 40)
            colour = wx.Colour(c.text if index == selected else c.secondary)
            glyph = NAV_GLYPHS.get(key)
            if key == "status":
                gc.SetBrush(wx.TRANSPARENT_BRUSH)
                gc.SetPen(wx.Pen(colour, 2))
                path = gc.CreatePath()
                path.AddArc(cx, cy, 10, 0.3, 5.9, True)
                gc.StrokePath(path)
                gc.SetBrush(wx.Brush(colour))
                gc.SetPen(wx.TRANSPARENT_PEN)
                gc.DrawEllipse(cx - 4, cy - 4, 8, 8)
            elif glyph:
                gc.SetFont(icon_font, colour)
                tw, th = gc.GetTextExtent(glyph)
                gc.DrawText(glyph, cx - tw / 2, cy - th / 2)
            if key == "conversations":
                _draw_badge(gc, self, _main_unread(self.nav_panel.main_window), cx + 8, cy - 18, c)
            if index == focused:
                gc.SetBrush(wx.TRANSPARENT_BRUSH)
                gc.SetPen(wx.Pen(wx.Colour(c.accent), 2))
                gc.DrawEllipse(cx - 22, cy - 22, 44, 44)
        # A thin edge towards the chat list, as in WhatsApp.
        gc.SetPen(wx.Pen(wx.Colour(c.divider), 1))
        gc.StrokeLine(width - 1, 0, width - 1, height)
        tooltip_index = self._hover
        tip = lst.GetItemText(tooltip_index) if 0 <= tooltip_index < lst.GetItemCount() else ""
        if (self.GetToolTipText() or "") != tip:
            self.SetToolTip(tip)


# Which navigation entry a shown panel belongs to (Alt+number switches the
# panel without moving the navigation list's own selection).
_PANEL_KEYS = (
    ("communities_panel", "communities"),
    ("channels_panel", "channels"),
    ("contacts_panel", "contacts"),
    ("calls_panel", "calls"),
    ("status_panel", "status"),
    ("locked_conversations_panel", "locked"),
    ("archived_conversations_panel", "archived"),
)


def active_nav_key(shown) -> str:
    """`shown(attribute) -> bool`; 'conversations' when no other panel is."""
    for attribute, key in _PANEL_KEYS:
        if shown(attribute):
            return key
    return "conversations"


def active_nav_index(main_window, keys, fallback) -> int:
    def shown(attribute):
        panel = getattr(main_window, attribute, None)
        return bool(panel) and panel.IsShown()
    key = active_nav_key(shown)
    return keys.index(key) if key in keys else fallback


def _main_unread(main_window) -> int:
    """Number of chats with unread messages in the main list."""
    try:
        from core.utils import effective_unread_count
        panel = main_window.conversations_panel
        return sum(1 for chat in getattr(panel, "chats_list", None) or []
                   if isinstance(chat, dict) and effective_unread_count(chat) > 0)
    except Exception:
        return 0


def _draw_badge(gc, win, count, x, y, c):
    if count <= 0:
        return
    text = str(count) if count < 100 else "99+"
    font = _font(win.GetFont(), 7.5, bold=True)
    gc.SetFont(font, wx.Colour(c.badge_text))
    tw, th = gc.GetTextExtent(text)
    w = max(18, tw + 10)
    gc.SetBrush(wx.Brush(wx.Colour(c.accent)))
    gc.SetPen(wx.TRANSPARENT_PEN)
    gc.DrawRoundedRectangle(x, y, w, 18, 9)
    gc.DrawText(text, x + (w - tw) / 2, y + (18 - th) / 2)


# ── Profile pictures ─────────────────────────────────────────────────────────

AVATAR_REFRESH_SECONDS = 3 * 24 * 3600
# Decoded pictures kept in memory; the oldest goes first (files stay on disk).
MAX_BITMAPS = 400
_PICTURE_SUFFIXES = ("@c.us", "@s.whatsapp.net", "@lid", "@g.us")


def avatar_wanted(jid: str) -> bool:
    """Only chats, contacts and groups have pictures (not status@broadcast,
    newsletters or the empty placeholder rows)."""
    return isinstance(jid, str) and jid.endswith(_PICTURE_SUFFIXES) and not jid.startswith("status@")


def circle_alpha(size: int) -> bytes:
    """Alpha channel of a size x size disc, with a one-pixel soft edge."""
    radius = size / 2.0
    out = bytearray(size * size)
    for y in range(size):
        dy = y + 0.5 - radius
        for x in range(size):
            dx = x + 0.5 - radius
            edge = radius - (dx * dx + dy * dy) ** 0.5
            out[y * size + x] = 255 if edge >= 1 else (0 if edge <= 0 else int(edge * 255))
    return bytes(out)


class AvatarCache:
    """Profile pictures for the views, fetched the way the "Profile picture"
    button does (local server, then WhatsApp's CDN), only for rows that are on
    screen, two at a time in the background, and kept on disk so the next
    start shows them at once. A contact without a picture (or hiding it) is
    remembered as such and asked again after a few days."""

    def __init__(self):
        import queue
        import threading
        self._bitmaps = {}      # (jid, size) -> wx.Bitmap | None
        self._state = {}        # jid -> "queued" | "none" | path
        self._index = None
        self._queue = queue.Queue()
        self._lock = threading.Lock()
        self._listeners = []
        self._main_window = None
        for number in range(2):
            threading.Thread(target=self._worker, name=f"wa_views-avatars-{number}", daemon=True).start()

    # -- disk --
    def _folder(self):
        from app_paths import data_path
        return data_path("avatars")

    def _load_index(self):
        if self._index is None:
            import json
            import os
            self._index = {}
            try:
                with open(os.path.join(self._folder(), "index.json"), encoding="utf-8") as fh:
                    self._index = json.load(fh)
            except Exception:
                self._index = {}
        return self._index

    def _save_index(self):
        import json
        import os
        try:
            os.makedirs(self._folder(), exist_ok=True)
            with open(os.path.join(self._folder(), "index.json"), "w", encoding="utf-8") as fh:
                json.dump(self._index, fh)
        except Exception:
            logging.debug("[avatars] index not saved", exc_info=True)

    @staticmethod
    def _key(jid):
        return hashlib.sha256(jid.encode("utf-8")).hexdigest()[:16]

    def _path(self, jid):
        import os
        return os.path.join(self._folder(), f"avatar_{self._key(jid)}.png")

    # -- public --
    def add_listener(self, window):
        self._listeners.append(window)

    def bitmap(self, main_window, jid, size):
        """The round picture for `jid` at `size`, or None (then initials are
        drawn, and the picture is fetched for next time)."""
        if not avatar_wanted(jid):
            return None
        self._main_window = main_window
        cached = self._bitmaps.get((jid, size), False)
        if cached is not False:
            return cached
        import os
        import time
        index = self._load_index()
        entry = index.get(self._key(jid))
        path = self._path(jid)
        fresh = entry is not None and time.time() - entry.get("t", 0) < AVATAR_REFRESH_SECONDS
        if entry and entry.get("ok") and os.path.exists(path):
            bitmap = self._round_bitmap(path, size)
            self._remember(jid, size, bitmap)
            if not fresh:
                self._enqueue(jid)
            return bitmap
        if not fresh:
            self._enqueue(jid)
        else:
            self._remember(jid, size, None)
        return None

    def _remember(self, jid, size, bitmap):
        self._bitmaps[(jid, size)] = bitmap
        while len(self._bitmaps) > MAX_BITMAPS:
            del self._bitmaps[next(iter(self._bitmaps))]

    def _enqueue(self, jid):
        with self._lock:
            if self._state.get(jid) == "queued":
                return
            self._state[jid] = "queued"
        self._queue.put(jid)

    @staticmethod
    def _round_bitmap(path, size):
        with wx.LogNull():
            image = wx.Image(path)
        if not image.IsOk():
            return None
        image = image.Scale(size, size, wx.IMAGE_QUALITY_HIGH)
        if not image.HasAlpha():
            image.InitAlpha()
        image.SetAlpha(circle_alpha(size))
        return wx.Bitmap(image)

    # -- background --
    def _worker(self):
        import time
        while True:
            jid = self._queue.get()
            ok = False
            try:
                ok = self._fetch(jid)
            except Exception:
                logging.debug("[avatars] fetch failed", exc_info=True)
            with self._lock:
                self._state.pop(jid, None)
            wx.CallAfter(self._done, jid, ok, time.time())

    def _fetch(self, jid):
        mw = self._main_window
        token = getattr(mw, "token", None)
        if not token:
            return False
        from core import profile_picture, tls_trust
        from core.api_client import api_get
        base_url = f"{mw.wpp_server}:{mw.wpp_port}"
        query = profile_picture.query_jid(jid, getattr(mw, "_lid_to_phone", None))
        contacts = getattr(mw, "contacts", None)
        fallback = (profile_picture.stored_picture_url(contacts, jid)
                    or profile_picture.stored_picture_url(contacts, query))
        data = profile_picture.fetch_profile_picture(
            base_url, token, query, api_get, tls_trust.get, fallback)
        if not data:
            return False
        import io
        import os
        with wx.LogNull():
            image = wx.Image(io.BytesIO(data))
        if not image.IsOk():
            return False
        side = min(image.GetWidth(), image.GetHeight())
        image = image.GetSubImage(wx.Rect((image.GetWidth() - side) // 2,
                                          (image.GetHeight() - side) // 2, side, side))
        image = image.Scale(128, 128, wx.IMAGE_QUALITY_HIGH)
        os.makedirs(self._folder(), exist_ok=True)
        return bool(image.SaveFile(self._path(jid), wx.BITMAP_TYPE_PNG))

    def _done(self, jid, ok, when):
        self._load_index()[self._key(jid)] = {"t": when, "ok": bool(ok)}
        self._save_index()
        for key in [k for k in self._bitmaps if k[0] == jid]:
            del self._bitmaps[key]
        for window in list(self._listeners):
            if window:
                window.Refresh(False)


AVATARS = None


def avatars() -> AvatarCache:
    global AVATARS
    if AVATARS is None:
        AVATARS = AvatarCache()
    return AVATARS


def draw_avatar(gc, view, main_window, jid, title, x, y, size, c, group=False):
    """A profile picture, or initials (a group icon for groups) on a colour."""
    bitmap = avatars().bitmap(main_window, jid, size) if main_window else None
    if bitmap is not None and bitmap.IsOk():
        gc.DrawBitmap(bitmap, x, y, size, size)
        return
    gc.SetBrush(wx.Brush(wx.Colour(avatar_colour(jid or title))))
    gc.SetPen(wx.TRANSPARENT_PEN)
    gc.DrawEllipse(x, y, size, size)
    if group:
        gc.SetFont(_icon_font(max(10, size // 3)), wx.Colour("#FFFFFF"))
        letters = GLYPH_GROUP
    else:
        gc.SetFont(_font(view.GetFont(), max(9, size / 4.2), bold=True), wx.Colour("#FFFFFF"))
        letters = initials(title) or "?"
    tw, th = gc.GetTextExtent(letters)
    gc.DrawText(letters, x + (size - tw) / 2, y + (size - th) / 2)


# ── Row lists: chats, archived, locked, calls, status ────────────────────────

def split_row_text(text: str) -> "tuple[str, str]":
    """'Name: what happened, when' -> ('Name', 'what happened, when')."""
    text = text or ""
    head, sep, rest = text.partition(": ")
    if sep and 0 < len(head) <= 60:
        return head, rest
    return text, ""


def split_when(text: str) -> "tuple[str, str]":
    """'missed voice call, 11/16/2026 08:13 PM' -> ('missed voice call',
    '11/16/2026'); text without a trailing date stays whole."""
    body, sep, tail = (text or "").rpartition(", ")
    if sep and any(ch.isdigit() for ch in tail) and len(tail) <= 24:
        return body, short_time(tail)
    return text or "", ""


class Row(dict):
    """title, subtitle, time, jid, unread, group, tick, ring ('unseen'/'seen'),
    header (a section caption instead of a row), muted_subtitle colour."""


def chat_rows(panel):
    """Rows of a chat list panel (main, archived, locked)."""
    from core.utils import effective_unread_count
    lst = panel.conversations_list

    def row(index):
        chats = getattr(panel, "chats_list", None) or []
        names = getattr(panel, "chat_names", None) or []
        if len(chats) == len(names) == lst.GetItemCount() and index < len(chats):
            chat, name = chats[index], names[index]
            preview = chat.get("_winzapp_preview") if isinstance(chat, dict) else None
            jid = chat.get("remoteJid", "") if isinstance(chat, dict) else ""
            if preview:
                subtitle, when = preview.get("text", ""), short_time(preview.get("time", ""))
            else:
                full = lst.GetItemText(index)
                subtitle, when = split_when(full[len(name):].strip() if full.startswith(name) else full)
            tick = 2 if preview and preview.get("from_me") and preview.get("status") else None
            return Row(title=name, subtitle=subtitle, time=when, jid=jid,
                       unread=effective_unread_count(chat), group=jid.endswith("@g.us"), tick=tick)
        title, subtitle = split_row_text(lst.GetItemText(index))
        return Row(title=title, subtitle=subtitle)
    return row


def call_rows(calls_panel, tab):
    from core.call_log import TAB_MISSED, call_log_in_tab
    lst = calls_panel._lists[tab]

    def row(index):
        entries = (getattr(calls_panel, "_rows", {}) or {}).get(tab) or []
        text = lst.GetItemText(index)
        title, rest = split_row_text(text)
        subtitle, when = split_when(rest)
        if index < len(entries) and len(entries) == lst.GetItemCount():
            jid = entries[index].get("jid", "")
            msg = entries[index].get("msg") or {}
            missed = call_log_in_tab(msg, TAB_MISSED)
            return Row(title=title, subtitle=subtitle, time=when, jid=jid,
                       group=jid.endswith("@g.us"), missed=missed, call=True)
        return Row(header=text)  # "No calls."
    return row


def status_rows(status_panel):
    lst = status_panel._status_list

    def row(index):
        text = lst.GetItemText(index)
        mapping = getattr(status_panel, "_status_row_contact", {}) or {}
        contacts = getattr(status_panel, "_status_contacts", []) or []
        contact_idx = mapping.get(index, -1)
        if text.startswith("— ") and text.endswith(" —"):
            return Row(header=text.strip("— ").strip())
        if index == 0 or contact_idx < 0 or contact_idx >= len(contacts):
            title, subtitle = split_row_text(text)
            me = getattr(status_panel.main_window, "_self_jid", "") if index == 0 else ""
            return Row(title=title, subtitle=subtitle, jid=me if isinstance(me, str) else "", mine=index == 0)
        entry = contacts[contact_idx]
        title, subtitle = split_row_text(text)
        when = ""
        statuses = entry.get("statuses") or []
        if statuses:
            try:
                ts = int(statuses[0].get("messageTimestamp", 0) or 0)
                if ts > 1_000_000_000_000:
                    ts //= 1000
                if ts:
                    moment = _dt.datetime.fromtimestamp(ts)
                    when = moment.strftime("%H:%M") if moment.date() == _dt.date.today() \
                        else moment.strftime("%d.%m.%Y")
            except Exception:
                when = ""
        return Row(title=entry.get("name") or title, subtitle=subtitle, time=when,
                   jid=entry.get("jid", "") or entry.get("remoteJid", ""),
                   ring="seen" if entry.get("viewed_all") else "unseen")
    return row


class RowListView(Overlay):
    """WhatsApp's two-line rows: avatar, title and time, then subtitle and
    unread badge. `row(index)` gives what to draw for each native row."""

    ROW = 72
    HEADER = 40

    def __init__(self, target, row, main_window, cover=None, title_text_colour=None):
        self.row = row
        self.main_window = main_window
        super().__init__(target, cover=cover)
        self._top = 0
        avatars().add_listener(self)
        self.Bind(wx.EVT_LEFT_DOWN, self._on_click)
        self.Bind(wx.EVT_LEFT_DCLICK, self._on_double)
        self.Bind(wx.EVT_RIGHT_UP, self._on_right)
        self.Bind(wx.EVT_MOUSEWHEEL, self._on_wheel)

    # Geometry: section headers are shorter than rows.
    def _heights(self):
        heights = []
        for index in range(self.target.GetItemCount()):
            try:
                heights.append(self.HEADER if self.row(index).get("header") else self.ROW)
            except Exception:
                heights.append(self.ROW)
        return heights

    def _offsets(self):
        offsets, y = [], 0
        for h in self._heights_cache:
            offsets.append(y)
            y += h
        return offsets, y

    def signature(self):
        lst = self.target
        count = lst.GetItemCount()
        first = self.hit(wx.Point(0, 0))
        first = max(0, first)
        visible = tuple(lst.GetItemText(i) for i in range(first, min(count, first + 30)))
        return (count, lst.GetFocusedItem(), lst.GetFirstSelected(), visible,
                wx.Window.FindFocus() is lst, self.GetClientSize().height)

    def on_content_changed(self):
        self._heights_cache = self._heights()
        self._keep_focused_visible()

    _heights_cache = ()

    def _max_top(self):
        _offsets, total = self._offsets()
        return max(0, total - self.GetClientSize().height)

    def _keep_focused_visible(self):
        focused = self.target.GetFocusedItem()
        offsets, _total = self._offsets()
        height = self.GetClientSize().height
        if 0 <= focused < len(offsets):
            y, h = offsets[focused], self._heights_cache[focused]
            if y < self._top:
                self._top = y
            elif y + h > self._top + height:
                self._top = y + h - height
        self._top = max(0, min(self._top, self._max_top()))

    def hit(self, pos):
        offsets, _total = self._offsets()
        y = pos.y + self._top
        for index, top in enumerate(offsets):
            if top <= y < top + self._heights_cache[index]:
                return index
        return -1

    def _on_wheel(self, event):
        steps = event.GetWheelRotation() / max(1, event.GetWheelDelta())
        self._top = max(0, min(self._top - int(steps * self.ROW * 2), self._max_top()))
        self.Refresh(False)

    def _on_click(self, event):
        index = self.hit(event.GetPosition())
        if index >= 0:
            _list_focus_row(self.target, index)
            self._keep_focused_visible()
            self.Refresh(False)

    def _on_double(self, event):
        index = self.hit(event.GetPosition())
        if index >= 0:
            _list_focus_row(self.target, index)
            _list_activate(self.target, index)

    def _on_right(self, event):
        index = self.hit(event.GetPosition())
        if index >= 0:
            _list_focus_row(self.target, index)
            _list_context_menu(self.target, self.ClientToScreen(event.GetPosition()))

    def draw(self, gc, dc, c):
        width, height = self.GetClientSize()
        dc.SetBackground(wx.Brush(wx.Colour(c.panel)))
        dc.Clear()
        lst = self.target
        if len(self._heights_cache) != lst.GetItemCount():
            self._heights_cache = self._heights()
        offsets, total = self._offsets()
        focused = lst.GetFocusedItem()
        has_focus = wx.Window.FindFocus() is lst
        base = self.GetFont()
        name_font = _font(base, 11.5)
        small_font = _font(base, 9.5)
        header_font = _font(base, 9.5, bold=True)
        for index, top in enumerate(offsets):
            h = self._heights_cache[index]
            y = top - self._top
            if y + h < 0:
                continue
            if y > height:
                break
            try:
                row = self.row(index)
            except Exception:
                row = Row(title=lst.GetItemText(index))
            if row.get("header"):
                gc.SetFont(header_font, wx.Colour(c.accent))
                gc.DrawText(row["header"], 20, y + 14)
                if index == focused and has_focus:
                    _ring(gc, 4, y + 4, width - 8, h - 8, c, True)
                continue
            if index == focused or index == self._hover:
                gc.SetBrush(wx.Brush(wx.Colour(c.row_selected if index == focused else c.row_hover)))
                gc.SetPen(wx.TRANSPARENT_PEN)
                gc.DrawRectangle(0, y, width, h)
            size = 49
            ax, ay = 14, y + (h - size) / 2
            ring = row.get("ring")
            if ring:
                gc.SetBrush(wx.TRANSPARENT_BRUSH)
                gc.SetPen(wx.Pen(wx.Colour(c.accent if ring == "unseen" else c.secondary), 2))
                gc.DrawEllipse(ax - 3, ay - 3, size + 6, size + 6)
            draw_avatar(gc, self, self.main_window, row.get("jid", ""), row.get("title", ""),
                        ax, ay, size, c, group=row.get("group", False))
            if row.get("mine"):
                gc.SetBrush(wx.Brush(wx.Colour(c.accent)))
                gc.SetPen(wx.Pen(wx.Colour(c.panel), 2))
                gc.DrawEllipse(ax + size - 18, ay + size - 18, 20, 20)
                gc.SetFont(_font(base, 10, bold=True), wx.Colour("#FFFFFF"))
                tw, th = gc.GetTextExtent("+")
                gc.DrawText("+", ax + size - 8 - tw / 2, ay + size - 8 - th / 2)
            left = ax + size + 14
            right = width - 16
            unread = row.get("unread") or 0
            when = row.get("time", "")
            gc.SetFont(small_font, wx.Colour(c.accent if unread else c.secondary))
            time_w = gc.GetTextExtent(when)[0] if when else 0
            if when:
                gc.DrawText(when, right - time_w, y + 14)
            title_colour = "#F15C6D" if row.get("missed") else c.text
            gc.SetFont(name_font, wx.Colour(title_colour))
            gc.DrawText(self.ellipsize(gc, row.get("title", ""), right - left - time_w - 8), left, y + 12)
            badge_w = 30 if unread else 0
            if unread:
                _draw_badge(gc, self, unread, right - 22, y + 40, c)
            sub_x = left
            if row.get("tick") is not None:
                _draw_ticks(gc, sub_x, y + 49, row["tick"], c)
                sub_x += 18
            if row.get("call"):
                gc.SetFont(_icon_font(9), wx.Colour("#F15C6D" if row.get("missed") else c.secondary))
                gc.DrawText(GLYPH_CALLS, sub_x, y + 42)
                sub_x += 18
            gc.SetFont(small_font, wx.Colour(c.secondary))
            gc.DrawText(self.ellipsize(gc, row.get("subtitle", ""), right - sub_x - badge_w), sub_x, y + 40)
            gc.SetPen(wx.Pen(wx.Colour(c.divider), 1))
            gc.StrokeLine(left, y + h - 1, width, y + h - 1)
            if index == focused and has_focus:
                gc.SetBrush(wx.TRANSPARENT_BRUSH)
                gc.SetPen(wx.Pen(wx.Colour(c.accent), 2))
                gc.DrawRoundedRectangle(2, y + 2, width - 4, h - 4, 8)
        _draw_scrollbar(gc, self._top, total, width, height, c)


class ChatListView(RowListView):
    def __init__(self, panel):
        self.panel = panel
        super().__init__(panel.conversations_list, chat_rows(panel), panel.main_window)


def _draw_scrollbar(gc, top, total, width, height, c):
    if total <= height or height <= 0:
        return
    thumb = max(30, height * height / total)
    y = (height - thumb) * top / max(1, total - height)
    gc.SetBrush(wx.Brush(wx.Colour(c.secondary).ChangeLightness(80 if c.dark else 120)))
    gc.SetPen(wx.TRANSPARENT_PEN)
    gc.DrawRoundedRectangle(width - 7, y + 2, 5, thumb - 4, 2.5)


# ── Messages ─────────────────────────────────────────────────────────────────

class MessageView(Overlay):
    """Message bubbles: yours on the right in green, others' on the left."""

    PAD = 8
    GAP = 4

    def __init__(self, panel, lst):
        self.panel = panel
        super().__init__(lst)
        self._top = 0
        self._layout = []         # [(y, height, kind, data)]
        self._total = 0
        self._stick_bottom = True
        self.Bind(wx.EVT_LEFT_DOWN, self._on_click)
        self.Bind(wx.EVT_LEFT_DCLICK, self._on_double)
        self.Bind(wx.EVT_RIGHT_UP, self._on_right)
        self.Bind(wx.EVT_MOUSEWHEEL, self._on_wheel)
        self.Bind(wx.EVT_SIZE, lambda e: (e.Skip(), self._relayout()))

    def sync_position(self):
        # Only the control the panel uses right now (classic or listbox mode).
        if self.target is not getattr(self.panel, "messages_list", None):
            if self.IsShown():
                self.Hide()
            return
        super().sync_position()

    def signature(self):
        lst = self.target
        count = lst.GetItemCount()
        texts = tuple(lst.GetItemText(i) for i in range(count))
        return (count, texts, lst.GetFocusedItem(), wx.Window.FindFocus() is lst,
                self.GetClientSize().width, id(getattr(self.panel, "_sorted_messages", None)))

    def on_content_changed(self):
        at_bottom = self._top >= self._total - self.GetClientSize().height - 4
        self._relayout()
        if self._stick_bottom or at_bottom:
            self._top = max(0, self._total - self.GetClientSize().height)
        self._keep_focused_visible()

    def _message(self, index):
        messages = getattr(self.panel, "_sorted_messages", None) or []
        if len(messages) != self.target.GetItemCount() or index >= len(messages):
            return None
        return messages[index]

    def _kind(self, msg):
        if msg is None:
            return "pill"
        is_sep = getattr(self.panel, "_is_separator", None)
        if is_sep is not None and is_sep(msg):
            return "pill"
        if msg.get("_type") == "empty_placeholder":
            return "pill"
        system = getattr(self.panel, "_is_system_event", None)
        if system is not None:
            try:
                if system(msg):
                    return "pill"
            except Exception:
                pass
        key = msg.get("key") or {}
        return "out" if key.get("fromMe") else "in"

    def _pieces(self, index, msg, kind):
        lst = self.target
        if kind == "pill":
            return {"text": lst.GetItemText(index)}
        panel = self.panel
        try:
            body = panel._get_message_content(msg) or ""
        except Exception:
            body = lst.GetItemText(index)
        sender = ""
        jid = ((getattr(panel, "conversation", None) or {}).get("remoteJid", ""))
        if kind == "in" and jid.endswith("@g.us"):
            try:
                sender = panel._sender_label(msg) or ""
            except Exception:
                sender = ""
        when = ""
        try:
            ts = panel._extract_timestamp(msg)
            if ts:
                value = ts.timestamp() if hasattr(ts, "timestamp") else float(ts)
                if value > 1_000_000_000_000:
                    value /= 1000
                when = _dt.datetime.fromtimestamp(value).strftime("%H:%M")
        except Exception:
            when = ""
        extras = []
        if msg.get("_edited"):
            try:
                extras.append(panel.main_window.i18n.t("status_edited"))
            except Exception:
                pass
        if msg.get("starred"):
            extras.append("★")
        reactions = ""
        try:
            counts = panel._reaction_counts((msg.get("key") or {}).get("id", ""))
            if counts:
                reactions = " ".join(f"{e} {n}" if n > 1 else e for e, n in counts.items())
        except Exception:
            pass
        return {"body": body, "sender": sender, "time": " ".join(extras + [when]).strip(),
                "tick": tick_level(msg) if kind == "out" else None, "reactions": reactions}

    def _relayout(self):
        width = self.GetClientSize().width
        if width <= 40:
            return
        lst = self.target
        dc = wx.ClientDC(self)
        gc = _context(dc)
        base = self.GetFont()
        self._body_font = _font(base, 11)
        self._meta_font = _font(base, 8.5)
        self._sender_font = _font(base, 9.5, bold=True)
        max_bubble = int(min(width * 0.65, 720))
        layout, y = [], 10
        previous_kind = None
        for index in range(lst.GetItemCount()):
            msg = self._message(index)
            kind = self._kind(msg)
            data = self._pieces(index, msg, kind)
            if kind == "pill":
                gc.SetFont(self._meta_font, wx.BLACK)
                lines = wrap_text(data["text"], width - 80, lambda s: gc.GetTextExtent(s)[0])
                line_h = gc.GetTextExtent("Ag")[1]
                h = len(lines) * line_h + 12
                data["lines"] = lines
                data["line_h"] = line_h
                data["w"] = max(gc.GetTextExtent(line)[0] for line in lines) + 24
                y += 6
                layout.append((y, h, kind, data))
                y += h + 6
                previous_kind = None
                continue
            gc.SetFont(self._meta_font, wx.BLACK)
            meta_w = gc.GetTextExtent(data["time"])[0] + (22 if data["tick"] is not None else 0)
            gc.SetFont(self._body_font, wx.BLACK)
            inner = max_bubble - 2 * self.PAD - 4
            lines = wrap_text(data["body"], inner, lambda s: gc.GetTextExtent(s)[0])
            line_h = gc.GetTextExtent("Ag")[1]
            text_w = max(gc.GetTextExtent(line)[0] for line in lines)
            last_w = gc.GetTextExtent(lines[-1])[0]
            # Time sits after the last line when it fits, else on a line of its own.
            meta_inline = last_w + meta_w + 10 <= inner
            h = len(lines) * line_h + 2 * self.PAD - 2
            if not meta_inline:
                h += line_h - 2
            sender_h = 0
            if data["sender"]:
                gc.SetFont(self._sender_font, wx.BLACK)
                sender_h = gc.GetTextExtent("Ag")[1] + 2
                text_w = max(text_w, gc.GetTextExtent(data["sender"])[0])
            h += sender_h
            reactions_h = 0
            if data["reactions"]:
                reactions_h = line_h + 6
            bw = max(text_w + (meta_w + 10 if meta_inline and len(lines) == 1 else 0), meta_w) + 2 * self.PAD
            bw = min(max_bubble, max(bw, 60))
            data.update(lines=lines, line_h=line_h, w=bw, meta_inline=meta_inline,
                        sender_h=sender_h, reactions_h=reactions_h)
            y += 2 if previous_kind == kind else 8
            layout.append((y, h + reactions_h, kind, data))
            y += h + reactions_h
            previous_kind = kind
        self._layout = layout
        self._total = y + 12
        self._top = max(0, min(self._top, self._max_top()))

    def _max_top(self):
        return max(0, self._total - self.GetClientSize().height)

    def _keep_focused_visible(self):
        focused = self.target.GetFocusedItem()
        if not (0 <= focused < len(self._layout)):
            return
        y, h, _kind, _data = self._layout[focused]
        height = self.GetClientSize().height
        if y < self._top:
            self._top = max(0, y - 10)
        elif y + h > self._top + height:
            self._top = y + h - height + 10
        self._top = max(0, min(self._top, self._max_top()))

    def hit(self, pos):
        y = pos.y + self._top
        for index, (top, h, _kind, _data) in enumerate(self._layout):
            if top - 3 <= y <= top + h + 3:
                return index
        return -1

    def _on_wheel(self, event):
        steps = event.GetWheelRotation() / max(1, event.GetWheelDelta())
        self._top = max(0, min(self._top - int(steps * 90), self._max_top()))
        self._stick_bottom = self._top >= self._max_top() - 2
        self.Refresh(False)

    def _on_click(self, event):
        index = self.hit(event.GetPosition())
        if index >= 0:
            _list_focus_row(self.target, index)
            self.Refresh(False)

    def _on_double(self, event):
        index = self.hit(event.GetPosition())
        if index >= 0:
            _list_focus_row(self.target, index)
            _list_activate(self.target, index)

    def _on_right(self, event):
        index = self.hit(event.GetPosition())
        if index >= 0:
            _list_focus_row(self.target, index)
            _list_context_menu(self.target, self.ClientToScreen(event.GetPosition()))

    def draw(self, gc, dc, c):
        width, height = self.GetClientSize()
        dc.SetBackground(wx.Brush(wx.Colour(c.chat_bg)))
        dc.Clear()
        if not self._layout and self.target.GetItemCount():
            self._relayout()
        lst = self.target
        focused = lst.GetFocusedItem()
        has_focus = wx.Window.FindFocus() is lst
        side = max(24, int(width * 0.06))
        for index, (top, h, kind, data) in enumerate(self._layout):
            y = top - self._top
            if y + h < 0 or y > height:
                continue
            ring = index == focused
            if kind == "pill":
                w = data["w"]
                x = (width - w) / 2
                gc.SetBrush(wx.Brush(wx.Colour(c.pill)))
                gc.SetPen(wx.TRANSPARENT_PEN)
                gc.DrawRoundedRectangle(x, y, w, h, 8)
                gc.SetFont(self._meta_font, wx.Colour(c.secondary))
                for n, line in enumerate(data["lines"]):
                    lw = gc.GetTextExtent(line)[0]
                    gc.DrawText(line, (width - lw) / 2, y + 6 + n * data["line_h"])
                if ring:
                    _ring(gc, x - 2, y - 2, w + 4, h + 4, c, has_focus)
                continue
            w = data["w"]
            bubble_h = h - data["reactions_h"]
            x = width - side - w if kind == "out" else side
            fill = c.out_bubble if kind == "out" else c.in_bubble
            gc.SetBrush(wx.Brush(wx.Colour(fill)))
            gc.SetPen(wx.TRANSPARENT_PEN)
            gc.DrawRoundedRectangle(x, y, w, bubble_h, 8)
            ty = y + self.PAD - 1
            if data["sender"]:
                gc.SetFont(self._sender_font, wx.Colour(sender_colour(data["sender"])))
                gc.DrawText(data["sender"], x + self.PAD, ty)
                ty += data["sender_h"]
            gc.SetFont(self._body_font, wx.Colour(c.bubble_text))
            for line in data["lines"]:
                gc.DrawText(line, x + self.PAD, ty)
                ty += data["line_h"]
            # Time and ticks, bottom-right inside the bubble
            gc.SetFont(self._meta_font, wx.Colour(c.meta if c.dark else "#667781"))
            meta = data["time"]
            mw, mh = gc.GetTextExtent(meta or " ")
            tick = data["tick"]
            tick_w = 20 if tick is not None else 0
            mx = x + w - self.PAD - mw - tick_w
            my = y + bubble_h - mh - 4
            gc.DrawText(meta, mx, my)
            if tick is not None:
                _draw_ticks(gc, mx + mw + 4, my + mh / 2, tick, c)
            if data["reactions"]:
                gc.SetFont(self._meta_font, wx.Colour(c.text))
                rw, rh = gc.GetTextExtent(data["reactions"])
                rx = x + 8 if kind == "in" else x + w - rw - 22
                gc.SetBrush(wx.Brush(wx.Colour(c.in_bubble if kind == "out" else c.pill)))
                gc.SetPen(wx.Pen(wx.Colour(c.chat_bg), 2))
                gc.DrawRoundedRectangle(rx, y + bubble_h - 4, rw + 14, rh + 6, (rh + 6) / 2)
                gc.DrawText(data["reactions"], rx + 7, y + bubble_h - 1)
            if ring:
                _ring(gc, x - 3, y - 3, w + 6, bubble_h + 6, c, has_focus)
        _draw_scrollbar(gc, self._top, self._total, width, height, c)


def _ring(gc, x, y, w, h, c, strong):
    gc.SetBrush(wx.TRANSPARENT_BRUSH)
    colour = wx.Colour(c.accent)
    if not strong:
        colour = wx.Colour(colour.Red(), colour.Green(), colour.Blue(), 110)
    gc.SetPen(wx.Pen(colour, 2))
    gc.DrawRoundedRectangle(x, y, w, h, 10)


def _draw_ticks(gc, x, cy, level, c):
    if level == 0:  # pending: a small clock
        gc.SetBrush(wx.TRANSPARENT_BRUSH)
        gc.SetPen(wx.Pen(wx.Colour(c.meta), 1))
        gc.DrawEllipse(x, cy - 5, 10, 10)
        gc.StrokeLine(x + 5, cy - 3, x + 5, cy)
        gc.StrokeLine(x + 5, cy, x + 7, cy + 1)
        return
    if level < 0:
        gc.SetPen(wx.Pen(wx.Colour("#F15C6D"), 2))
        gc.StrokeLine(x + 5, cy - 5, x + 5, cy + 1)
        gc.StrokeLine(x + 5, cy + 3, x + 5, cy + 4)
        return
    colour = wx.Colour(c.read_tick if level >= 3 else c.meta)
    gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(colour).Width(1.6)))

    def tick(dx):
        path = gc.CreatePath()
        path.MoveToPoint(x + dx, cy)
        path.AddLineToPoint(x + dx + 3, cy + 3)
        path.AddLineToPoint(x + dx + 9, cy - 4)
        gc.StrokePath(path)

    tick(0)
    if level >= 2:
        tick(5)


# ── Filter chips ─────────────────────────────────────────────────────────────

class FilterChips(Overlay):
    """The chat filter radio group drawn as WhatsApp's chips."""

    def __init__(self, radio):
        super().__init__(radio)
        self.Bind(wx.EVT_LEFT_UP, self._on_click)

    def _chips(self, gc=None):
        radio = self.target
        dc = None
        if gc is None:
            dc = wx.ClientDC(self)
            gc = _context(dc)
        gc.SetFont(_font(self.GetFont(), 9.5), wx.BLACK)
        chips, x = [], 4
        height = self.GetClientSize().height
        for index in range(radio.GetCount()):
            label = radio.GetString(index).replace("&", "")
            tw, th = gc.GetTextExtent(label)
            w = tw + 28
            chips.append((index, label, wx.Rect(int(x), int((height - 30) / 2), int(w), 30)))
            x += w + 8
        return chips

    def signature(self):
        radio = self.target
        focus = wx.Window.FindFocus()
        return (radio.GetSelection(), radio.GetCount(),
                focus is radio or (focus is not None and focus.GetParent() is radio))

    def hit(self, pos):
        for index, _label, rect in self._chips():
            if rect.Contains(pos):
                return index
        return -1

    def _on_click(self, event):
        index = self.hit(event.GetPosition())
        radio = self.target
        if index < 0 or index == radio.GetSelection():
            return
        radio.SetSelection(index)
        radio.SetFocus()
        evt = wx.CommandEvent(wx.wxEVT_RADIOBOX, radio.GetId())
        evt.SetEventObject(radio)
        evt.SetInt(index)
        radio.GetEventHandler().ProcessEvent(evt)

    def draw(self, gc, dc, c):
        parent = self.GetParent()
        dc.SetBackground(wx.Brush(parent.GetBackgroundColour()))
        dc.Clear()
        radio = self.target
        focus = wx.Window.FindFocus()
        focused = focus is radio or (focus is not None and focus.GetParent() is radio)
        for index, label, rect in self._chips(gc):
            on = index == radio.GetSelection()
            gc.SetBrush(wx.Brush(wx.Colour(c.chip_on if on else (c.row_hover if index == self._hover else c.chip))))
            gc.SetPen(wx.TRANSPARENT_PEN)
            gc.DrawRoundedRectangle(rect.x, rect.y, rect.width, rect.height, rect.height / 2)
            gc.SetFont(_font(self.GetFont(), 9.5), wx.Colour(c.chip_on_text if on else c.secondary))
            tw, th = gc.GetTextExtent(label)
            gc.DrawText(label, rect.x + (rect.width - tw) / 2, rect.y + (rect.height - th) / 2)
            if on and focused:
                gc.SetBrush(wx.TRANSPARENT_BRUSH)
                gc.SetPen(wx.Pen(wx.Colour(c.accent), 2))
                gc.DrawRoundedRectangle(rect.x - 2, rect.y - 2, rect.width + 4, rect.height + 4,
                                        rect.height / 2 + 2)


# ── Installing ───────────────────────────────────────────────────────────────

class NotebookPageRows(RowListView):
    """Rows of a list on a notebook page, covering the whole page area of the
    notebook (its native frame included), shown only for the current page."""

    def __init__(self, target, row, main_window, notebook):
        self.notebook = notebook
        super().__init__(target, row, main_window, cover=notebook)

    def sync_position(self):
        if not self or not self.cover:
            return
        nb = self.notebook
        page = self.target.GetParent()
        shown = nb.IsShown() and nb.GetCurrentPage() is page
        if shown != self.IsShown():
            self.Show(shown)
        if not shown:
            return
        rect = nb.GetRect()
        strip = max(28, page.GetPosition().y + 2)
        rect.y += strip
        rect.height -= strip
        if self.GetRect() != rect:
            self.SetSize(rect)
        self.Raise()


class NotebookChips(FilterChips):
    """A notebook's tabs (the Calls panel's "All / Missed / ...") drawn as
    chips over the native tab strip; the pages below stay as they are."""

    def sync_position(self):
        if not self or not self.cover:
            return
        nb = self.target
        shown = nb.IsShown() and nb.GetPageCount() > 0
        if shown != self.IsShown():
            self.Show(shown)
        if not shown:
            return
        rect = nb.GetRect()
        page = nb.GetPage(nb.GetSelection() if nb.GetSelection() >= 0 else 0)
        strip = max(28, page.GetPosition().y + 2) if page else 30
        rect.height = min(rect.height, strip)
        if self.GetRect() != rect:
            self.SetSize(rect)
        self.Raise()

    def _chips(self, gc=None):
        nb = self.target
        if gc is None:
            dc = wx.ClientDC(self)
            gc = _context(dc)
        gc.SetFont(_font(self.GetFont(), 9.5), wx.BLACK)
        chips, x = [], 4
        height = self.GetClientSize().height
        for index in range(nb.GetPageCount()):
            label = nb.GetPageText(index).replace("&", "")
            tw, _th = gc.GetTextExtent(label)
            w = tw + 28
            chips.append((index, label, wx.Rect(int(x), max(0, int((height - 28) / 2)), int(w), 28)))
            x += w + 8
        return chips

    def signature(self):
        nb = self.target
        focus = wx.Window.FindFocus()
        return (nb.GetSelection(), nb.GetPageCount(), focus is nb)

    def _on_click(self, event):
        index = self.hit(event.GetPosition())
        nb = self.target
        if index < 0 or index == nb.GetSelection():
            return
        nb.SetSelection(index)  # sends the page-changed events
        nb.SetFocus()

    def draw(self, gc, dc, c):
        parent = self.GetParent()
        dc.SetBackground(wx.Brush(parent.GetBackgroundColour()))
        dc.Clear()
        nb = self.target
        focused = wx.Window.FindFocus() is nb
        for index, label, rect in self._chips(gc):
            on = index == nb.GetSelection()
            gc.SetBrush(wx.Brush(wx.Colour(c.chip_on if on else (c.row_hover if index == self._hover else c.chip))))
            gc.SetPen(wx.TRANSPARENT_PEN)
            gc.DrawRoundedRectangle(rect.x, rect.y, rect.width, rect.height, rect.height / 2)
            gc.SetFont(_font(self.GetFont(), 9.5), wx.Colour(c.chip_on_text if on else c.secondary))
            tw, th = gc.GetTextExtent(label)
            gc.DrawText(label, rect.x + (rect.width - tw) / 2, rect.y + (rect.height - th) / 2)
            if on and focused:
                gc.SetBrush(wx.TRANSPARENT_BRUSH)
                gc.SetPen(wx.Pen(wx.Colour(c.accent), 2))
                gc.DrawRoundedRectangle(rect.x - 2, rect.y - 2, rect.width + 4, rect.height + 4,
                                        rect.height / 2 + 2)


# ── Installing ───────────────────────────────────────────────────────────────

def _install_side_panels(main_window, views):
    """Archived, locked, calls and status: the same rows as the chat list."""
    for name in ("archived_conversations_panel", "locked_conversations_panel"):
        side = getattr(main_window, name, None)
        lst = getattr(side, "conversations_list", None)
        if isinstance(lst, wx.ListCtrl):
            views.append(RowListView(lst, chat_rows(side), main_window))
        radio = getattr(side, "_filter_radio", None)
        if radio is not None:
            views.append(FilterChips(radio))
    calls = getattr(main_window, "calls_panel", None)
    for tab, lst in (getattr(calls, "_lists", None) or {}).items():
        if isinstance(lst, wx.ListCtrl):
            views.append(NotebookPageRows(lst, call_rows(calls, tab), main_window, calls.notebook))
    notebook = getattr(calls, "notebook", None)
    if notebook is not None:
        views.append(NotebookChips(notebook))
    status = getattr(main_window, "status_panel", None)
    lst = getattr(status, "_status_list", None)
    if isinstance(lst, wx.ListCtrl):
        views.append(RowListView(lst, status_rows(status), main_window))


def install(main_window):
    """Lay the views over the main window's native controls (once)."""
    panel = getattr(main_window, "conversations_panel", None)
    nav = getattr(main_window, "navigation_panel", None)
    if panel is None or getattr(panel, "_wa_views", None) is not None:
        for view in getattr(panel, "_wa_views", None) or []:
            view.Refresh(False)
        return
    views = []
    try:
        if nav is not None:
            views.append(NavRail(nav))
        views.append(ChatListView(panel))
        for lst in getattr(panel, "_message_list_controls", {}).values():
            if isinstance(lst, wx.ListCtrl):
                views.append(MessageView(panel, lst))
        radio = getattr(panel, "_filter_radio", None)
        if radio is not None:
            views.append(FilterChips(radio))
    except Exception:
        logging.warning("[wa_views] could not install", exc_info=True)
    try:
        _install_side_panels(main_window, views)
    except Exception:
        logging.warning("[wa_views] side panels not installed", exc_info=True)
    panel._wa_views = views
