"""Light and dark colour themes in WhatsApp's own palette.

WinZapp is built from plain native wx controls so screen readers see exactly
what Windows puts there. A theme therefore never replaces a control or changes
its role: it only recolours what already exists, using the colour APIs wx
offers plus the Windows dark-mode switches (title bar, scroll bars, menus,
combo boxes, list headers) that the system's own apps use.

"system" (the default) touches nothing at all: no hook is installed and the
window looks and behaves exactly as before this module existed.

Windows are themed as they appear: wx's Show()/ShowModal() are wrapped once a
theme is chosen, each themed top-level window re-checks its controls when it
is activated or a child takes the focus, and a slow timer catches controls
created later inside a window that is already on screen.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from dataclasses import dataclass

import wx

THEME_SYSTEM = "system"
THEME_LIGHT = "light"
THEME_DARK = "dark"
THEMES = (THEME_SYSTEM, THEME_LIGHT, THEME_DARK)


@dataclass(frozen=True)
class Palette:
    """Colours of one theme, as #RRGGBB strings."""

    dark: bool
    window: str        # dialogs, panels, the frame itself
    surface: str       # lists and trees (WhatsApp's chat list)
    field: str         # edit fields and combo boxes (WhatsApp's input box)
    text: str          # every label and item
    caption: str       # title bar and menu bar (Windows 11 only for the title bar)
    caption_text: str
    menu_hot: str      # menu bar item under the mouse / opened


# WhatsApp Web / Desktop colours.
LIGHT = Palette(
    dark=False,
    window="#F0F2F5",
    surface="#FFFFFF",
    field="#FFFFFF",
    text="#111B21",
    caption="#008069",
    caption_text="#FFFFFF",
    menu_hot="#D9FDD3",
)

DARK = Palette(
    dark=True,
    window="#202C33",
    surface="#111B21",
    field="#2A3942",
    text="#E9EDEF",
    caption="#202C33",
    caption_text="#E9EDEF",
    menu_hot="#2A3942",
)


def normalize_theme(value) -> str:
    """The stored setting as one of THEMES; anything unknown is "system"."""
    if isinstance(value, str) and value.strip().lower() in THEMES:
        return value.strip().lower()
    return THEME_SYSTEM


def palette_for(theme) -> "Palette | None":
    """The palette of a theme, or None for "system" (leave Windows' look)."""
    theme = normalize_theme(theme)
    if theme == THEME_DARK:
        return DARK
    if theme == THEME_LIGHT:
        return LIGHT
    return None


def hex_to_colorref(value: str) -> int:
    """'#RRGGBB' -> Win32 COLORREF (0x00BBGGRR)."""
    value = value.lstrip("#")
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return r | (g << 8) | (b << 16)


# ── State ────────────────────────────────────────────────────────────────────

_current_theme = THEME_SYSTEM
_palette: "Palette | None" = None
# Bumped on every theme change so each window is recoloured exactly once
# per theme (the marker lives on the window's Python wrapper).
_generation = 0
_hooks_installed = False
_timer: "wx.Timer | None" = None
_MARK = "_winzapp_theme_generation"


def current_theme() -> str:
    return _current_theme


def set_theme(theme) -> None:
    """Switch to `theme` and recolour every window already on screen."""
    global _current_theme, _palette, _generation
    theme = normalize_theme(theme)
    previous = _palette
    _current_theme = theme
    _palette = palette_for(theme)
    if _palette is None and previous is None:
        return  # "system" from the start: change nothing at all
    _generation += 1
    if sys.platform != "win32":
        return
    try:
        _win32.set_app_mode(_palette)
    except Exception:
        logging.debug("[theme] app mode not available", exc_info=True)
    if _palette is not None:
        _install_hooks()
    for tlw in list(wx.GetTopLevelWindows()):
        try:
            theme_tree(tlw, force=True)
        except Exception:
            logging.debug("[theme] could not recolour a window", exc_info=True)


# ── Hooks ────────────────────────────────────────────────────────────────────

def _install_hooks():
    global _hooks_installed, _timer
    if _hooks_installed:
        return
    _hooks_installed = True

    def wrap_show(cls):
        if "Show" not in cls.__dict__:
            return
        # getattr, not cls.__dict__: sip's raw method descriptor is not callable.
        original = getattr(cls, "Show")

        def Show(self, show=True):
            if show and _palette is not None:
                try:
                    theme_tree(self)
                    if isinstance(self, wx.Dialog):
                        fit_on_screen(self)
                except Exception:
                    logging.debug("[theme] Show hook failed", exc_info=True)
            return original(self, show)

        Show.__doc__ = getattr(original, "__doc__", None)
        setattr(cls, "Show", Show)

    for cls in (wx.Window, wx.TopLevelWindow, wx.Frame, wx.Dialog):
        wrap_show(cls)

    original_modal = wx.Dialog.ShowModal

    def ShowModal(self):
        if _palette is not None:
            try:
                theme_tree(self)
                fit_on_screen(self)
            except Exception:
                logging.debug("[theme] ShowModal hook failed", exc_info=True)
        return original_modal(self)

    wx.Dialog.ShowModal = ShowModal

    # Controls added to a window that is already visible never pass through
    # Show(). Re-checking the active window now and then is cheap: windows
    # already in the current theme are skipped.
    _timer = wx.Timer()
    _timer.Bind(wx.EVT_TIMER, _on_timer)
    _timer.Start(1000)


def _on_timer(_event):
    if _palette is None:
        return
    try:
        win = wx.GetActiveWindow()
        if win:
            theme_tree(wx.GetTopLevelParent(win) or win)
    except Exception:
        logging.debug("[theme] timer pass failed", exc_info=True)


def _on_activate(event):
    event.Skip()
    if _palette is not None and event.GetActive():
        win = event.GetEventObject()
        wx.CallAfter(_safe_theme_tree, win)


def _on_child_focus(event):
    event.Skip()
    if _palette is None:
        return
    win = event.GetWindow()
    if win:
        parent = win.GetParent() or win
        _safe_theme_tree(parent)


def _safe_theme_tree(win):
    try:
        if win:
            theme_tree(win)
    except Exception:
        logging.debug("[theme] recolour failed", exc_info=True)


# ── Recolouring ──────────────────────────────────────────────────────────────

def theme_tree(win, force=False):
    """Recolour `win` and every child under it that is not current yet."""
    if not win:
        return
    if isinstance(win, wx.TopLevelWindow):
        if not getattr(win, "_winzapp_theme_bound", False):
            try:
                win.Bind(wx.EVT_ACTIVATE, _on_activate)
                win.Bind(wx.EVT_CHILD_FOCUS, _on_child_focus)
                win._winzapp_theme_bound = True
            except Exception:
                pass
    changed = _theme_branch(win, force)
    tlw = win if isinstance(win, wx.TopLevelWindow) else wx.GetTopLevelParent(win)
    # The menu bar is often attached after the frame was first themed.
    if (tlw and _palette is not None and _palette.dark and sys.platform == "win32"
            and isinstance(tlw, wx.Frame) and tlw.GetMenuBar() is not None):
        _win32.dark_menubar(tlw, _palette)
    if changed and tlw and sys.platform == "win32":
        try:
            _win32.theme_native_buttons(tlw.GetHandle(), _palette)
        except Exception:
            logging.debug("[theme] native button pass failed", exc_info=True)
        if force:
            tlw.Refresh()
            if isinstance(tlw, wx.Frame) and tlw.GetMenuBar() is not None:
                _win32.user32.DrawMenuBar(tlw.GetHandle())
            _win32.redraw(tlw.GetHandle())


def _theme_branch(win, force) -> bool:
    changed = False
    if force or getattr(win, _MARK, None) != _generation:
        try:
            _theme_one(win, _palette)
        except Exception:
            logging.debug("[theme] %s not recoloured", type(win).__name__, exc_info=True)
        try:
            setattr(win, _MARK, _generation)
        except Exception:
            pass
        changed = True
    for child in win.GetChildren():
        if isinstance(child, wx.TopLevelWindow):
            continue  # themed on its own Show()
        if _theme_branch(child, force):
            changed = True
    return changed


def _col(value: "str | None"):
    return wx.Colour(value) if value else wx.NullColour


# Windows we never repaint: pictures and video keep their own background.
_SKIP = (wx.StaticBitmap,)


def _theme_one(win, pal: "Palette | None"):
    if isinstance(win, _SKIP):
        return
    if getattr(win, "winzapp_keep_colours", False):
        return
    hwnd = win.GetHandle() if sys.platform == "win32" else 0
    dark = bool(pal and pal.dark)
    text = _col(pal.text if pal else None)

    if isinstance(win, wx.TopLevelWindow):
        win.SetBackgroundColour(_col(pal.window if pal else None))
        # "Own": children must not inherit it (see the check box note below).
        win.SetOwnForegroundColour(text)
        if hwnd:
            _win32.title_bar(hwnd, pal)
            _win32.scrollbars(hwnd, dark)
        return

    if isinstance(win, wx.ListCtrl):
        win.SetBackgroundColour(_col(pal.surface if pal else None))
        win.SetForegroundColour(text)
        win.SetTextColour(text if pal else wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOWTEXT))
        # Windows' dark column headings keep black text.
        win.SetHeaderAttr(wx.ItemAttr(text, wx.NullColour, wx.NullFont) if dark else wx.ItemAttr())
        if hwnd:
            _win32.list_view(hwnd, dark)
        win.Refresh()
        return

    if isinstance(win, (wx.ListBox, wx.TreeCtrl, wx.VListBox)):
        win.SetBackgroundColour(_col(pal.surface if pal else None))
        win.SetForegroundColour(text)
        if hwnd:
            _win32.explorer(hwnd, dark, "Explorer" if isinstance(win, wx.TreeCtrl) else None,
                            allow=not isinstance(win, wx.ListBox))
        win.Refresh()
        return

    if isinstance(win, (wx.ComboBox, wx.Choice)):
        win.SetBackgroundColour(_col(pal.field if pal else None))
        win.SetForegroundColour(text)
        if hwnd:
            _win32.combo(hwnd, dark)
        win.Refresh()
        return

    if isinstance(win, (wx.TextCtrl, wx.SearchCtrl, wx.SpinCtrl)):
        win.SetBackgroundColour(_col(pal.field if pal else None))
        win.SetForegroundColour(text)
        if hwnd:
            _win32.explorer(hwnd, dark)
            if isinstance(win, wx.TextCtrl) and not win.IsMultiLine():
                # TE_DONTWRAP gives single-line fields a horizontal scroll
                # bar; with the dark theme it is drawn inside the field and
                # covers the value ("200" showed as a grey bar).
                _win32.drop_scrollbars(hwnd)
                install_field_text(win)
        win.Refresh()
        return

    if isinstance(win, wx.StatusBar):
        win.SetBackgroundColour(_col(pal.window if pal else None))
        install_status_text(win)
        win.Refresh()
        return

    if isinstance(win, (wx.CheckBox, wx.RadioButton)):
        # NEVER give these a foreground colour, by any route: wx then turns
        # them into owner-drawn push buttons, which screen readers announce
        # as "button" with no checked state, and radio groups stop answering
        # the arrow keys. A colour they inherited is dropped here too (a null
        # colour turns owner-drawing back off). install_flat_check() paints
        # them instead; the native control underneath is untouched.
        if win.GetForegroundColour() != wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNTEXT) \
                or _win32.is_owner_drawn(hwnd):
            win.SetForegroundColour(wx.NullColour)
        install_flat_check(win)
        win.Refresh()
        return

    if isinstance(win, wx.RadioBox):
        win.SetForegroundColour(text)  # its caption; items: theme_native_buttons()
        win.Refresh()
        return

    if type(win).__name__ == "CommandLinkButton":
        win.Refresh()  # painted as the chat header by ui/whatsapp_layout.py
        return

    if isinstance(win, wx.Button) or type(win).__name__ == "ToggleButton":
        if hwnd:
            _win32.explorer(hwnd, dark)
        install_flat_button(win)
        win.Refresh()
        return

    if type(win).__name__ == "HyperlinkCtrl":
        return  # keeps the system link colour, readable on both

    if isinstance(win, (wx.StaticText, wx.StaticBox, wx.Slider, wx.Gauge)):
        win.SetForegroundColour(text)
        win.Refresh()
        return

    # Panels, notebooks, scrolled windows and anything else that holds children.
    win.SetBackgroundColour(_col(pal.window if pal else None))
    win.SetOwnForegroundColour(text)
    if hwnd and isinstance(win, wx.ScrolledWindow):
        _win32.scrollbars(hwnd, dark)
    win.Refresh()


# Hints and disabled fields on DARK.field: 4.5:1 or better.
HINT_COLOUR = "#AEBAC1"


# ── Flat buttons ─────────────────────────────────────────────────────────────

BUTTON_COLOURS = {
    # dark: (face, hover, pressed, border, text, disabled text, focus ring)
    True: ("#2A3942", "#364A55", "#1F2C33", None, "#E9EDEF", "#8696A0", "#00A884"),
    False: ("#FFFFFF", "#F5F6F6", "#E9EDEF", "#D1D7DB", "#111B21", "#8696A0", "#008069"),
}


def strip_mnemonic(label: str) -> str:
    """'Re&fresh lists' -> 'Refresh lists'; '&&' stays one '&'."""
    return label.replace("&&", "\x00").replace("&", "").replace("\x00", "&")


def button_colours():
    """Button colours for the theme in use; Windows' own for "system"."""
    if _palette is not None:
        return BUTTON_COLOURS[_palette.dark]
    get = lambda key: wx.SystemSettings.GetColour(key).GetAsString(wx.C2S_HTML_SYNTAX)
    return (get(wx.SYS_COLOUR_BTNFACE), get(wx.SYS_COLOUR_3DLIGHT), get(wx.SYS_COLOUR_3DSHADOW),
            get(wx.SYS_COLOUR_3DSHADOW), get(wx.SYS_COLOUR_BTNTEXT), get(wx.SYS_COLOUR_GRAYTEXT),
            get(wx.SYS_COLOUR_HIGHLIGHT))


_ICON_FONTS = {}


def icon_font(size):
    if size not in _ICON_FONTS:
        font = None
        for face in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
            candidate = wx.Font(size, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL,
                                wx.FONTWEIGHT_NORMAL, faceName=face)
            if candidate.IsOk() and candidate.GetFaceName() == face:
                font = candidate
                break
        _ICON_FONTS[size] = font or wx.Font(size, wx.FONTFAMILY_DEFAULT,
                                            wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL)
    return _ICON_FONTS[size]


def install_flat_button(button):
    """Paint a button flat with rounded corners, the way WhatsApp's are.

    Only WM_PAINT is taken over, and only while a colour theme is active
    ("system" leaves Windows' own drawing): clicks, keyboard, default-button
    handling and what the screen reader reports all stay the native button's.
    """
    if getattr(button, "_winzapp_flat", False):
        return
    button._winzapp_flat = True
    state = {"hover": False, "down": False}

    def on_paint(event):
        if _palette is None and not getattr(button, "winzapp_always_flat", False):
            event.Skip()
            return
        face, hover, pressed, border, text, disabled, ring = button_colours()
        dc = wx.PaintDC(button)
        width, height = button.GetClientSize()
        parent = button.GetParent()
        dc.SetBackground(wx.Brush(parent.GetBackgroundColour() if parent else wx.Colour(face)))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        icon = getattr(button, "winzapp_icon", None)
        primary = getattr(button, "winzapp_icon_primary", False)
        if icon:
            # Icon buttons are round, like WhatsApp's; the primary one
            # (new chat) is a filled green circle.
            size = min(width, height) - 2
            x0, y0 = (width - size) / 2, (height - size) / 2
            if primary or state["hover"] or state["down"]:
                gc.SetBrush(wx.Brush(wx.Colour(ring if primary else hover)))
                gc.SetPen(wx.TRANSPARENT_PEN)
                gc.DrawEllipse(x0, y0, size, size)
            if button.HasFocus():
                gc.SetBrush(wx.TRANSPARENT_BRUSH)
                gc.SetPen(wx.Pen(wx.Colour(ring if not primary else text), 2))
                gc.DrawEllipse(x0 + 1, y0 + 1, size - 2, size - 2)
            glyph_colour = "#FFFFFF" if primary else (text if button.IsEnabled() else disabled)
            gc.SetFont(icon_font(14), wx.Colour(glyph_colour))
            tw, th = gc.GetTextExtent(icon)
            gc.DrawText(icon, (width - tw) / 2, (height - th) / 2)
            return
        fill = pressed if state["down"] else hover if state["hover"] else face
        gc.SetBrush(wx.Brush(wx.Colour(fill)))
        gc.SetPen(wx.Pen(wx.Colour(border), 1) if border else wx.TRANSPARENT_PEN)
        gc.DrawRoundedRectangle(0.5, 0.5, width - 1.5, height - 1.5, 7)
        if button.HasFocus():
            gc.SetBrush(wx.TRANSPARENT_BRUSH)
            gc.SetPen(wx.Pen(wx.Colour(ring), 2))
            gc.DrawRoundedRectangle(1.5, 1.5, width - 3.5, height - 3.5, 6)
        dc.SetFont(button.GetFont())
        dc.SetTextForeground(wx.Colour(text if button.IsEnabled() else disabled))
        dc.DrawLabel(strip_mnemonic(button.GetLabel()), wx.Rect(0, 0, width, height), wx.ALIGN_CENTER)

    def set_state(key, value):
        def handler(event):
            event.Skip()
            if state.get(key) != value:
                state[key] = value
                if key == "hover" and not value:
                    state["down"] = False
                button.Refresh()
        return handler

    def refresh(event):
        event.Skip()
        button.Refresh()

    button.Bind(wx.EVT_PAINT, on_paint)
    button.Bind(wx.EVT_ERASE_BACKGROUND,
                lambda e: None if (_palette is not None or getattr(button, "winzapp_always_flat", False)) else e.Skip())
    button.Bind(wx.EVT_ENTER_WINDOW, set_state("hover", True))
    button.Bind(wx.EVT_LEAVE_WINDOW, set_state("hover", False))
    button.Bind(wx.EVT_LEFT_DOWN, set_state("down", True))
    button.Bind(wx.EVT_LEFT_UP, set_state("down", False))
    button.Bind(wx.EVT_SET_FOCUS, refresh)
    button.Bind(wx.EVT_KILL_FOCUS, refresh)
    # A little taller: WhatsApp's buttons are roomier than Windows' default.
    # Width stays the native best size, which follows later label changes.
    button.SetMinSize((-1, max(button.GetBestSize().height + 6, 30)))


# ── Status bar and text fields ───────────────────────────────────────────────

def install_status_text(bar):
    """Windows writes the status bar in black whatever colour it is given,
    unreadable on the dark theme: draw its fields in the theme's text colour.
    The native bar still holds the text a screen reader asks for."""
    if getattr(bar, "_winzapp_status_text", False):
        return
    bar._winzapp_status_text = True

    def on_paint(event):
        if _palette is None or not _palette.dark:
            event.Skip()
            return
        dc = wx.PaintDC(bar)
        dc.SetBackground(wx.Brush(wx.Colour(_palette.window)))
        dc.Clear()
        dc.SetFont(bar.GetFont())
        dc.SetTextForeground(wx.Colour(_palette.text))
        for index in range(bar.GetFieldsCount()):
            rect = bar.GetFieldRect(index)
            text = wx.Control.Ellipsize(bar.GetStatusText(index), dc, wx.ELLIPSIZE_END, max(1, rect.width - 8))
            dc.DrawLabel(text, wx.Rect(rect.x + 4, rect.y, rect.width - 8, rect.height),
                         wx.ALIGN_LEFT | wx.ALIGN_CENTER_VERTICAL)

    bar.Bind(wx.EVT_PAINT, on_paint)
    bar.Bind(wx.EVT_ERASE_BACKGROUND,
             lambda e: None if _palette is not None and _palette.dark else e.Skip())


def field_text(value, hint, enabled, focused):
    """What install_field_text() draws itself, as (text, is_hint), or None
    when Windows' own drawing is right."""
    if not enabled:
        return (value, False) if value else (hint, True)
    if not value and hint and not focused:
        return hint, True
    return None


def install_field_text(field):
    """In the dark theme Windows leaves a disabled field light and writes the
    hint in a grey too faint to read; draw those two states. While the field
    is in use everything is Windows' own."""
    if getattr(field, "_winzapp_field_text", False):
        return
    field._winzapp_field_text = True

    def drawn():
        if _palette is None or not _palette.dark or field.GetWindowStyleFlag() & wx.TE_PASSWORD:
            return None
        return field_text(field.GetValue(), field.GetHint(), field.IsEnabled(), field.HasFocus())

    def on_paint(event):
        content = drawn()
        if content is None:
            event.Skip()
            return
        dc = wx.PaintDC(field)
        dc.SetBackground(wx.Brush(field.GetBackgroundColour()))
        dc.Clear()
        dc.SetFont(field.GetFont())
        dc.SetTextForeground(wx.Colour(HINT_COLOUR))
        width, height = field.GetClientSize()
        left = getattr(field, "winzapp_margin", 4)
        dc.DrawLabel(content[0], wx.Rect(left, 0, max(1, width - left), height),
                     wx.ALIGN_LEFT | wx.ALIGN_CENTER_VERTICAL)

    def refresh(event):
        event.Skip()
        field.Refresh()

    field.Bind(wx.EVT_PAINT, on_paint)
    field.Bind(wx.EVT_ERASE_BACKGROUND, lambda e: e.Skip() if drawn() is None else None)
    field.Bind(wx.EVT_SET_FOCUS, refresh)
    field.Bind(wx.EVT_KILL_FOCUS, refresh)


# ── Check boxes and radio buttons ────────────────────────────────────────────

# HWNDs of check boxes / radio buttons drawn by install_flat_check().
PAINTED_CHECKS = set()


def install_flat_check(control):
    """Draw a check box or radio button large and clear: a green box with a
    white tick (a green dot for a radio button) when it is on, a grey outline
    when it is off, the label in the theme's text colour.

    Only the painting changes, and only while a colour theme is active: the
    control stays a native check box / radio button, so clicking, Space,
    groups and what the screen reader reports ("checked", "not checked") are
    exactly as before."""
    if getattr(control, "_winzapp_check", False):
        return
    control._winzapp_check = True
    is_radio = isinstance(control, wx.RadioButton)
    try:
        PAINTED_CHECKS.add(control.GetHandle())
    except Exception:
        pass

    def on_paint(event):
        if _palette is None:
            event.Skip()
            return
        face, hover, pressed, border, text, disabled, ring = BUTTON_COLOURS[_palette.dark]
        dc = wx.PaintDC(control)
        width, height = control.GetClientSize()
        parent = control.GetParent()
        dc.SetBackground(wx.Brush(parent.GetBackgroundColour() if parent else wx.Colour(_palette.window)))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        box = control.FromDIP(18)
        x0, y0 = 1, (height - box) / 2
        on = bool(control.GetValue())
        enabled = control.IsEnabled()
        accent = wx.Colour(ring if enabled else disabled)
        outline = wx.Colour("#8696A0" if enabled else disabled)
        if is_radio:
            gc.SetBrush(wx.TRANSPARENT_BRUSH)
            gc.SetPen(wx.Pen(accent if on else outline, 2))
            gc.DrawEllipse(x0 + 1, y0 + 1, box - 2, box - 2)
            if on:
                gc.SetBrush(wx.Brush(accent))
                gc.SetPen(wx.TRANSPARENT_PEN)
                dot = box * 0.5
                gc.DrawEllipse(x0 + (box - dot) / 2, y0 + (box - dot) / 2, dot, dot)
        elif on:
            gc.SetBrush(wx.Brush(accent))
            gc.SetPen(wx.TRANSPARENT_PEN)
            gc.DrawRoundedRectangle(x0, y0, box, box, 4)
            pen = gc.CreatePen(wx.GraphicsPenInfo(wx.Colour("#FFFFFF")).Width(2.2))
            gc.SetPen(pen)
            path = gc.CreatePath()
            path.MoveToPoint(x0 + box * 0.22, y0 + box * 0.52)
            path.AddLineToPoint(x0 + box * 0.42, y0 + box * 0.72)
            path.AddLineToPoint(x0 + box * 0.78, y0 + box * 0.30)
            gc.StrokePath(path)
        else:
            gc.SetBrush(wx.TRANSPARENT_BRUSH)
            gc.SetPen(wx.Pen(outline, 2))
            gc.DrawRoundedRectangle(x0 + 1, y0 + 1, box - 2, box - 2, 4)
        label = strip_mnemonic(control.GetLabel())
        dc.SetFont(control.GetFont())
        dc.SetTextForeground(wx.Colour(text if enabled else disabled))
        tw, th = dc.GetTextExtent(label or " ")
        tx = int(x0 + box + control.FromDIP(8))
        ty = int((height - th) / 2)
        dc.DrawText(label, tx, ty)
        if control.HasFocus():
            gc.SetBrush(wx.TRANSPARENT_BRUSH)
            gc.SetPen(wx.Pen(wx.Colour(ring), 1))
            gc.DrawRoundedRectangle(tx - 3, ty - 2, tw + 6, th + 4, 4)

    def refresh(event):
        event.Skip()
        control.Refresh()

    control.Bind(wx.EVT_PAINT, on_paint)
    control.Bind(wx.EVT_ERASE_BACKGROUND, lambda e: None if _palette is not None else e.Skip())
    control.Bind(wx.EVT_SET_FOCUS, refresh)
    control.Bind(wx.EVT_KILL_FOCUS, refresh)
    control.Bind(wx.EVT_CHECKBOX if not is_radio else wx.EVT_RADIOBUTTON, refresh)
    control.Bind(wx.EVT_LEFT_UP, refresh)
    control.Bind(wx.EVT_KEY_UP, refresh)
    # Room for the bigger box and the gap before the label.
    best = control.GetBestSize()
    control.SetMinSize((best.width + control.FromDIP(14), max(best.height, control.FromDIP(24))))


def fit_on_screen(window):
    """Keep a top-level window inside its display: the Settings dialog sized
    itself to its tallest page and opened with its title bar and tabs above
    the top of the screen."""
    try:
        index = wx.Display.GetFromWindow(window)
        area = wx.Display(index if index != wx.NOT_FOUND else 0).GetClientArea()
        rect = window.GetRect()
        width, height = min(rect.width, area.width), min(rect.height, area.height)
        if (width, height) != (rect.width, rect.height):
            window.SetSize(width, height)
            rect = window.GetRect()
        x = min(max(rect.x, area.x), area.x + area.width - rect.width)
        y = min(max(rect.y, area.y), area.y + area.height - rect.height)
        if (x, y) != (rect.x, rect.y):
            window.Move(x, y)
    except Exception:
        logging.debug("[theme] fit_on_screen failed", exc_info=True)


# ── Win32 ────────────────────────────────────────────────────────────────────

class _Win32:
    """Windows' dark-mode switches. Every call is best effort: on a Windows
    that lacks one, the window simply keeps that part of its old look."""

    def __init__(self):
        self.ok = sys.platform == "win32"
        self._menubar_procs = {}
        self._brushes = {}
        self._check_proc = None
        self._check_subclassed = set()
        if not self.ok:
            return
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.gdi32 = ctypes.WinDLL("gdi32")
        self.uxtheme = ctypes.WinDLL("uxtheme")
        try:
            self.dwmapi = ctypes.WinDLL("dwmapi")
        except OSError:
            self.dwmapi = None
        try:
            self.comctl32 = ctypes.WinDLL("comctl32")
        except OSError:
            self.comctl32 = None

        self.SetWindowTheme = self.uxtheme.SetWindowTheme
        self.SetWindowTheme.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
        self.SetWindowTheme.restype = ctypes.c_long

        def ordinal(n, restype, *argtypes):
            try:
                fn = self.uxtheme[n]
                fn.restype = restype
                fn.argtypes = list(argtypes)
                return fn
            except (AttributeError, OSError):
                return None

        build = sys.getwindowsversion().build
        modern = build >= 17763  # Windows 10 1809: first with these exports
        self._allow_dark_for_window = ordinal(133, wintypes.BOOL, wintypes.HWND, wintypes.BOOL) if modern else None
        self._set_preferred_app_mode = ordinal(135, ctypes.c_int, ctypes.c_int) if build >= 18362 else None
        self._flush_menu_themes = ordinal(136, None) if modern else None
        self._refresh_policy = ordinal(104, None) if modern else None

        u = self.user32
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.GetWindowLongW.restype = ctypes.c_long
        u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.SendMessageW.restype = ctypes.c_ssize_t
        u.RedrawWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.HRGN, wintypes.UINT]
        u.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.MapWindowPoints.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
        u.GetWindowDC.argtypes = [wintypes.HWND]
        u.GetWindowDC.restype = wintypes.HDC
        u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        u.GetMenuItemInfoW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.BOOL, ctypes.c_void_p]
        u.GetMenuBarInfo.argtypes = [wintypes.HWND, wintypes.LONG, wintypes.LONG, ctypes.c_void_p]
        u.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
        self.gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
        self.gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
        self.gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
        self.gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
        self.gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        self.gdi32.SelectObject.restype = wintypes.HGDIOBJ
        self.gdi32.CreateFontIndirectW.argtypes = [ctypes.c_void_p]
        self.gdi32.CreateFontIndirectW.restype = wintypes.HFONT
        if self.dwmapi is not None:
            self.dwmapi.DwmSetWindowAttribute.argtypes = [
                wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

    # -- helpers --

    def _set_theme(self, hwnd, app, idlist=None):
        try:
            self.SetWindowTheme(hwnd, app, idlist)
        except Exception:
            pass

    def _allow(self, hwnd, dark):
        if self._allow_dark_for_window is not None:
            try:
                self._allow_dark_for_window(hwnd, bool(dark))
            except Exception:
                pass

    def brush(self, colour: str):
        b = self._brushes.get(colour)
        if b is None:
            b = self.gdi32.CreateSolidBrush(hex_to_colorref(colour))
            self._brushes[colour] = b
        return b

    def redraw(self, hwnd):
        if not self.ok or not hwnd:
            return
        # RDW_INVALIDATE | RDW_ERASE | RDW_FRAME | RDW_ALLCHILDREN | RDW_UPDATENOW
        self.user32.RedrawWindow(hwnd, None, None, 0x1 | 0x4 | 0x400 | 0x80 | 0x100)

    # -- whole-application switches --

    def set_app_mode(self, pal):
        if not self.ok:
            return
        if self._set_preferred_app_mode is not None:
            # 0 Default, 2 ForceDark, 3 ForceLight: popup menus follow this.
            mode = 0 if pal is None else (2 if pal.dark else 3)
            self._set_preferred_app_mode(mode)
        if self._refresh_policy is not None:
            self._refresh_policy()
        if self._flush_menu_themes is not None:
            self._flush_menu_themes()

    # -- per-window switches --

    def title_bar(self, hwnd, pal):
        if not self.ok or self.dwmapi is None:
            return
        value = ctypes.c_int(1 if (pal and pal.dark) else 0)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new, pre-20H1)
            if self.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), 4) == 0:
                break
        # Windows 11: WhatsApp-coloured caption. 0xFFFFFFFF = system default.
        default = 0xFFFFFFFF
        caption = wintypes.DWORD(hex_to_colorref(pal.caption) if pal else default)
        caption_text = wintypes.DWORD(hex_to_colorref(pal.caption_text) if pal else default)
        self.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), 4)
        self.dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(caption_text), 4)

    def scrollbars(self, hwnd, dark):
        if not self.ok:
            return
        self._allow(hwnd, dark)
        self._set_theme(hwnd, "DarkMode_Explorer" if dark else None)

    def explorer(self, hwnd, dark, light=None, allow=True):
        """Dark scroll bars and buttons; `light` is the theme the control
        had before (wx gives tree and list views "Explorer", others none).
        Pass allow=False for a list box: allowed dark, Windows fills its
        selected row with white under text this theme already made light."""
        if not self.ok:
            return
        self._allow(hwnd, dark and allow)
        self._set_theme(hwnd, "DarkMode_Explorer" if dark else light)

    def combo(self, hwnd, dark):
        if not self.ok:
            return
        self._allow(hwnd, dark)
        self._set_theme(hwnd, "DarkMode_CFD" if dark else None)

    def list_view(self, hwnd, dark):
        if not self.ok:
            return
        self._allow(hwnd, dark)
        self._set_theme(hwnd, "DarkMode_Explorer" if dark else "Explorer")
        header = self.user32.SendMessageW(hwnd, 0x101F, 0, 0)  # LVM_GETHEADER
        if header:
            self._allow(header, dark)
            self._set_theme(header, "ItemsView" if dark else None)
            self.user32.SendMessageW(header, 0x031A, 0, 0)  # WM_THEMECHANGED

    def theme_native_buttons(self, top_hwnd, pal):
        """Check boxes and radio buttons, including the ones inside a
        wx.RadioBox (native sub-windows wx does not list as children).

        Their visual style draws the label in black whatever colour is asked
        for, so in the dark theme they drop it and draw classically: the
        label then takes the theme colour from the parent's
        WM_CTLCOLORSTATIC, and the control keeps its check box / radio role.
        """
        if not self.ok or not top_hwnd:
            return
        dark = bool(pal and pal.dark)
        found = []
        buf = ctypes.create_unicode_buffer(32)

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(hwnd, _lparam):
            try:
                self.user32.GetClassNameW(hwnd, buf, 32)
                if buf.value.lower() == "button":
                    kind = self.user32.GetWindowLongW(hwnd, -16) & 0xF  # GWL_STYLE
                    if kind in (2, 3, 4, 5, 6, 9):
                        found.append(hwnd)
            except Exception:
                pass
            return True

        self.user32.EnumChildWindows(top_hwnd, visit, 0)
        for hwnd in found:
            if hwnd in PAINTED_CHECKS:
                continue  # drawn by install_flat_check()
            # The rest are the radio buttons inside a wx.RadioBox: native
            # sub-windows with no wx object to bind a paint handler to.
            # They get the same look through a window subclass.
            self._set_theme(hwnd, None, None)
            if pal is not None:
                self.paint_check_subwindow(hwnd)
            self.user32.RedrawWindow(hwnd, None, None, 0x1 | 0x4)

    def drop_scrollbars(self, hwnd):
        if not self.ok or not hwnd:
            return
        style = self.user32.GetWindowLongW(hwnd, -16)
        if style & (0x00100000 | 0x00200000):
            self.user32.SetWindowLongW(hwnd, -16, style & ~(0x00100000 | 0x00200000))
            self.user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)

    def is_owner_drawn(self, hwnd):
        if not self.ok or not hwnd:
            return False
        return (self.user32.GetWindowLongW(hwnd, -16) & 0xF) == 0xB  # BS_OWNERDRAW

    # -- radio buttons inside wx.RadioBox --

    def paint_check_subwindow(self, hwnd):
        if self.comctl32 is None or hwnd in self._check_subclassed:
            return
        try:
            proc = self._check_proc or _make_check_subclass(self)
            self._check_proc = proc
            if self.comctl32.SetWindowSubclass(hwnd, proc, 0x57AA, 0):
                self._check_subclassed.add(hwnd)
        except Exception:
            logging.warning("[theme] radio subclass unavailable", exc_info=True)

    # -- dark menu bar --

    def dark_menubar(self, frame, pal):
        """The menu bar is drawn by Windows outside any control colour; in
        the dark theme it is painted through the undocumented UAH messages
        that Explorer and Notepad++ use. Light and system leave it native."""
        if not self.ok or self.comctl32 is None:
            return
        hwnd = frame.GetHandle()
        if hwnd in self._menubar_procs:
            return
        try:
            proc = _make_menubar_subclass(self)
        except Exception:
            logging.warning("[theme] menu bar subclass unavailable", exc_info=True)
            return
        if self.comctl32.SetWindowSubclass(hwnd, proc, 0x57A9, 0):
            self._menubar_procs[hwnd] = proc  # keep the callback alive
            logging.info("[theme] dark menu bar installed")
        else:
            logging.warning("[theme] SetWindowSubclass failed")
        self.user32.DrawMenuBar(hwnd)
        self.redraw(hwnd)


# ── Menu bar painting (WM_UAHDRAWMENU / WM_UAHDRAWMENUITEM) ─────────────────

WM_NCPAINT = 0x0085
WM_NCACTIVATE = 0x0086
WM_UAHDRAWMENU = 0x0091
WM_UAHDRAWMENUITEM = 0x0092
WM_NCDESTROY = 0x0082


class _UAHMENU(ctypes.Structure):
    _fields_ = [("hmenu", wintypes.HMENU), ("hdc", wintypes.HDC), ("dwFlags", wintypes.DWORD)]


class _DRAWITEMSTRUCT(ctypes.Structure):
    _fields_ = [
        ("CtlType", wintypes.UINT), ("CtlID", wintypes.UINT), ("itemID", wintypes.UINT),
        ("itemAction", wintypes.UINT), ("itemState", wintypes.UINT),
        ("hwndItem", wintypes.HWND), ("hDC", wintypes.HDC), ("rcItem", wintypes.RECT),
        ("itemData", ctypes.c_size_t),
    ]


class _UAHMENUITEMMETRICS(ctypes.Union):
    _fields_ = [("rgsizeBar", wintypes.SIZE * 2), ("rgsizePopup", wintypes.SIZE * 4)]


class _UAHMENUPOPUPMETRICS(ctypes.Structure):
    _fields_ = [("rgcx", wintypes.DWORD * 4), ("fUpdateMaxWidths", wintypes.DWORD)]


class _UAHMENUITEM(ctypes.Structure):
    _fields_ = [("iPosition", ctypes.c_int), ("umim", _UAHMENUITEMMETRICS),
                ("umpm", _UAHMENUPOPUPMETRICS)]


class _UAHDRAWMENUITEM(ctypes.Structure):
    _fields_ = [("dis", _DRAWITEMSTRUCT), ("um", _UAHMENU), ("umi", _UAHMENUITEM)]


class _MENUBARINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcBar", wintypes.RECT), ("hMenu", wintypes.HMENU),
                ("hwndMenu", wintypes.HWND), ("fFlags", wintypes.DWORD)]


class _MENUITEMINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT), ("fMask", wintypes.UINT), ("fType", wintypes.UINT),
        ("fState", wintypes.UINT), ("wID", wintypes.UINT), ("hSubMenu", wintypes.HMENU),
        ("hbmpChecked", wintypes.HBITMAP), ("hbmpUnchecked", wintypes.HBITMAP),
        ("dwItemData", ctypes.c_size_t), ("dwTypeData", wintypes.LPWSTR),
        ("cch", wintypes.UINT), ("hbmpItem", wintypes.HBITMAP),
    ]


class _LOGFONTW(ctypes.Structure):
    _fields_ = [
        ("lfHeight", wintypes.LONG), ("lfWidth", wintypes.LONG), ("lfEscapement", wintypes.LONG),
        ("lfOrientation", wintypes.LONG), ("lfWeight", wintypes.LONG), ("lfItalic", wintypes.BYTE),
        ("lfUnderline", wintypes.BYTE), ("lfStrikeOut", wintypes.BYTE), ("lfCharSet", wintypes.BYTE),
        ("lfOutPrecision", wintypes.BYTE), ("lfClipPrecision", wintypes.BYTE),
        ("lfQuality", wintypes.BYTE), ("lfPitchAndFamily", wintypes.BYTE),
        ("lfFaceName", wintypes.WCHAR * 32),
    ]


class _NONCLIENTMETRICSW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT), ("iBorderWidth", ctypes.c_int), ("iScrollWidth", ctypes.c_int),
        ("iScrollHeight", ctypes.c_int), ("iCaptionWidth", ctypes.c_int),
        ("iCaptionHeight", ctypes.c_int), ("lfCaptionFont", _LOGFONTW),
        ("iSmCaptionWidth", ctypes.c_int), ("iSmCaptionHeight", ctypes.c_int),
        ("lfSmCaptionFont", _LOGFONTW), ("iMenuWidth", ctypes.c_int),
        ("iMenuHeight", ctypes.c_int), ("lfMenuFont", _LOGFONTW), ("lfStatusFont", _LOGFONTW),
        ("lfMessageFont", _LOGFONTW), ("iPaddedBorderWidth", ctypes.c_int),
    ]


_SUBCLASSPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    ctypes.c_size_t, ctypes.c_size_t)


def _make_menubar_subclass(w: _Win32):
    comctl = w.comctl32
    comctl.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    comctl.DefSubclassProc.restype = ctypes.c_ssize_t
    comctl.SetWindowSubclass.argtypes = [wintypes.HWND, _SUBCLASSPROC, ctypes.c_size_t, ctypes.c_size_t]
    comctl.RemoveWindowSubclass.argtypes = [wintypes.HWND, _SUBCLASSPROC, ctypes.c_size_t]
    user32, gdi32 = w.user32, w.gdi32
    font_cache = {}
    failures = []

    def menu_font():
        if "font" not in font_cache:
            ncm = _NONCLIENTMETRICSW()
            ncm.cbSize = ctypes.sizeof(_NONCLIENTMETRICSW)
            ok = user32.SystemParametersInfoW(0x29, ncm.cbSize, ctypes.byref(ncm), 0)
            font_cache["font"] = gdi32.CreateFontIndirectW(ctypes.byref(ncm.lfMenuFont)) if ok else None
        return font_cache["font"]

    def paint_bar(hwnd, hdc):
        mbi = _MENUBARINFO()
        mbi.cbSize = ctypes.sizeof(_MENUBARINFO)
        if not user32.GetMenuBarInfo(hwnd, -3, 0, ctypes.byref(mbi)):  # OBJID_MENU
            return
        win = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(win))
        rc = mbi.rcBar
        rc.left -= win.left
        rc.right -= win.left
        rc.top -= win.top
        rc.bottom -= win.top
        user32.FillRect(hdc, ctypes.byref(rc), w.brush(_palette.caption))

    def paint_item(lparam):
        udmi = ctypes.cast(lparam, ctypes.POINTER(_UAHDRAWMENUITEM)).contents
        text = ctypes.create_unicode_buffer(256)
        mii = _MENUITEMINFOW()
        mii.cbSize = ctypes.sizeof(_MENUITEMINFOW)
        mii.fMask = 0x40  # MIIM_STRING
        mii.dwTypeData = ctypes.cast(text, wintypes.LPWSTR)
        mii.cch = 255
        user32.GetMenuItemInfoW(udmi.um.hmenu, udmi.umi.iPosition, True, ctypes.byref(mii))
        state = udmi.dis.itemState
        hot = state & (0x0040 | 0x0001)  # ODS_HOTLIGHT | ODS_SELECTED
        disabled = state & (0x0004 | 0x0002)  # ODS_DISABLED | ODS_GRAYED
        flags = 0x1 | 0x4 | 0x20  # DT_CENTER | DT_VCENTER | DT_SINGLELINE
        if state & 0x0100:  # ODS_NOACCEL
            flags |= 0x100000  # DT_HIDEPREFIX
        hdc = udmi.um.hdc
        rc = udmi.dis.rcItem
        user32.FillRect(hdc, ctypes.byref(rc), w.brush(_palette.menu_hot if hot else _palette.caption))
        old_font = None
        font = menu_font()
        if font:
            old_font = gdi32.SelectObject(hdc, font)
        gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
        colour = "#8696A0" if disabled else _palette.caption_text
        gdi32.SetTextColor(hdc, hex_to_colorref(colour))
        user32.DrawTextW(hdc, text.value, -1, ctypes.byref(rc), flags)
        if old_font:
            gdi32.SelectObject(hdc, old_font)

    def paint_line(hwnd):
        # The one-pixel light line Windows draws between menu bar and client.
        client = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(client))
        user32.MapWindowPoints(hwnd, None, ctypes.byref(client), 2)
        win = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(win))
        line = wintypes.RECT(client.left - win.left, client.top - win.top - 1,
                             client.right - win.left, client.top - win.top)
        hdc = user32.GetWindowDC(hwnd)
        if hdc:
            user32.FillRect(hdc, ctypes.byref(line), w.brush(_palette.caption))
            user32.ReleaseDC(hwnd, hdc)

    @_SUBCLASSPROC
    def proc(hwnd, msg, wparam, lparam, _id, _ref):
        if _palette is not None and _palette.dark:
            try:
                if msg == WM_UAHDRAWMENU:
                    um = ctypes.cast(lparam, ctypes.POINTER(_UAHMENU)).contents
                    paint_bar(hwnd, um.hdc)
                    return 0
                if msg == WM_UAHDRAWMENUITEM:
                    paint_item(lparam)
                    return 0
                if msg in (WM_NCPAINT, WM_NCACTIVATE):
                    result = comctl.DefSubclassProc(hwnd, msg, wparam, lparam)
                    paint_line(hwnd)
                    return result
            except Exception:
                if not failures:
                    logging.warning("[theme] menu bar paint failed", exc_info=True)
                failures.append(1)
        if msg == WM_NCDESTROY:
            comctl.RemoveWindowSubclass(hwnd, proc, 0x57A9)
        return comctl.DefSubclassProc(hwnd, msg, wparam, lparam)

    return proc


class _PAINTSTRUCT(ctypes.Structure):
    _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL), ("fIncUpdate", wintypes.BOOL),
                ("rgbReserved", ctypes.c_byte * 32)]


def _make_check_subclass(w):
    """Paint a native check box / radio button sub-window (a wx.RadioBox's
    items) like install_flat_check() paints wx's own: GDI only, since these
    windows have no wx object. Messages other than painting go through."""
    comctl = w.comctl32
    comctl.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    comctl.DefSubclassProc.restype = ctypes.c_ssize_t
    comctl.SetWindowSubclass.argtypes = [wintypes.HWND, _SUBCLASSPROC, ctypes.c_size_t, ctypes.c_size_t]
    comctl.RemoveWindowSubclass.argtypes = [wintypes.HWND, _SUBCLASSPROC, ctypes.c_size_t]
    user32, gdi32 = w.user32, w.gdi32
    user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.c_void_p]
    user32.BeginPaint.restype = wintypes.HDC
    user32.EndPaint.argtypes = [wintypes.HWND, ctypes.c_void_p]
    user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
    user32.GetFocus.restype = wintypes.HWND
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.FrameRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
    gdi32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.COLORREF]
    gdi32.CreatePen.restype = wintypes.HPEN
    gdi32.GetStockObject.restype = wintypes.HGDIOBJ
    gdi32.Ellipse.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    gdi32.RoundRect.argtypes = [wintypes.HDC] + [ctypes.c_int] * 6
    pens = {}

    def pen(colour, width):
        key = (colour, width)
        if key not in pens:
            pens[key] = gdi32.CreatePen(0, width, hex_to_colorref(colour))
        return pens[key]

    def paint(hwnd):
        pal = _palette
        face, hover, pressed, border, text, disabled, ring = BUTTON_COLOURS[pal.dark]
        ps = _PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        try:
            rc = wintypes.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rc))
            user32.FillRect(hdc, ctypes.byref(rc), w.brush(pal.window))
            style = user32.GetWindowLongW(hwnd, -16)
            radio = (style & 0xF) in (4, 9)
            enabled = not style & 0x08000000  # WS_DISABLED
            on = user32.SendMessageW(hwnd, 0x00F0, 0, 0) == 1  # BM_GETCHECK
            height = rc.bottom - rc.top
            box, gap = max(12, min(18, height - 4)), 8
            font = user32.SendMessageW(hwnd, 0x0031, 0, 0)  # WM_GETFONT
            old_font = gdi32.SelectObject(hdc, font) if font else None
            buf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, buf, 512)
            measured = wintypes.RECT()
            # DT_CALCRECT | DT_SINGLELINE | DT_HIDEPREFIX
            user32.DrawTextW(hdc, buf.value, -1, ctypes.byref(measured), 0x400 | 0x20 | 0x100000)
            if 1 + box + gap + measured.right > rc.right:
                box, gap = min(box, 13), 4  # Windows sized the item for its own circle
            x0, y0 = 1, (height - box) // 2
            accent = ring if enabled else disabled
            outline = "#8696A0" if enabled else disabled
            null_brush = gdi32.GetStockObject(5)
            null_pen = gdi32.GetStockObject(8)
            old_pen = gdi32.SelectObject(hdc, pen(accent if on else outline, 2))
            old_brush = gdi32.SelectObject(hdc, null_brush)
            if radio:
                gdi32.Ellipse(hdc, x0 + 1, y0 + 1, x0 + box, y0 + box)
                if on:
                    gdi32.SelectObject(hdc, null_pen)
                    gdi32.SelectObject(hdc, w.brush(accent))
                    inset = box // 4 + 1
                    gdi32.Ellipse(hdc, x0 + inset, y0 + inset, x0 + box - inset + 1, y0 + box - inset + 1)
            else:
                if on:
                    gdi32.SelectObject(hdc, w.brush(accent))
                gdi32.RoundRect(hdc, x0 + 1, y0 + 1, x0 + box, y0 + box, 5, 5)
                if on:
                    gdi32.SelectObject(hdc, pen("#FFFFFF", 2))
                    points = (wintypes.POINT * 3)(
                        wintypes.POINT(int(x0 + box * 0.24), int(y0 + box * 0.52)),
                        wintypes.POINT(int(x0 + box * 0.43), int(y0 + box * 0.71)),
                        wintypes.POINT(int(x0 + box * 0.78), int(y0 + box * 0.31)))
                    gdi32.Polyline(hdc, points, 3)
            gdi32.SelectObject(hdc, old_pen)
            gdi32.SelectObject(hdc, old_brush)
            gdi32.SetBkMode(hdc, 1)
            gdi32.SetTextColor(hdc, hex_to_colorref(text if enabled else disabled))
            trc = wintypes.RECT(x0 + box + gap, 0, rc.right, rc.bottom)
            # DT_SINGLELINE | DT_VCENTER | DT_HIDEPREFIX | DT_END_ELLIPSIS
            user32.DrawTextW(hdc, buf.value, -1, ctypes.byref(trc), 0x20 | 0x4 | 0x100000 | 0x8000)
            if user32.GetFocus() == hwnd:
                frc = wintypes.RECT(trc.left - 3, trc.top + 1, trc.right - 1, trc.bottom - 1)
                user32.FrameRect(hdc, ctypes.byref(frc), w.brush(ring))
            if old_font:
                gdi32.SelectObject(hdc, old_font)
        finally:
            user32.EndPaint(hwnd, ctypes.byref(ps))

    repaint_after = {0x00F1, 0x00F3, 0x0007, 0x0008, 0x000A, 0x000C, 0x0201, 0x0202, 0x0101, 0x0100}

    @_SUBCLASSPROC
    def proc(hwnd, msg, wparam, lparam, _id, _ref):
        if _palette is not None:
            try:
                if msg == 0x000F:  # WM_PAINT
                    paint(hwnd)
                    return 0
                if msg == 0x0014:  # WM_ERASEBKGND
                    return 1
                if msg in repaint_after:
                    result = comctl.DefSubclassProc(hwnd, msg, wparam, lparam)
                    user32.InvalidateRect(hwnd, None, False)
                    return result
            except Exception:
                pass
        if msg == WM_NCDESTROY:
            comctl.RemoveWindowSubclass(hwnd, proc, 0x57AA)
            w._check_subclassed.discard(hwnd)
        return comctl.DefSubclassProc(hwnd, msg, wparam, lparam)

    return proc


_win32 = _Win32()
