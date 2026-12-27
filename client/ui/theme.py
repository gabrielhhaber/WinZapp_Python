"""Light and dark colour themes in WhatsApp's own palette.

WinZapp is built from plain native wx controls so screen readers see exactly
what Windows puts there. A theme therefore never replaces a control or changes
its role: it only recolours what already exists, using the colour APIs wx
offers plus the Windows dark-mode switches (title bar, scroll bars, menus,
combo boxes, list headers) that the system's own apps use.

"system" (the default) touches nothing at all: no hook is installed and the
window looks and behaves exactly as before this module existed.

The colours are in ui/theme_colours.py and the Win32 calls in
ui/theme_win32.py.

Windows are themed as they appear: wx's Show()/ShowModal() are wrapped once a
theme is chosen, each themed top-level window re-checks its controls when it
is activated or a child takes the focus, and a slow timer catches controls
created later inside a window that is already on screen.
"""

from __future__ import annotations

import logging
import sys

import wx

from core.appearance import set_radio_box_text
from ui.theme_colours import (BUTTON_COLOURS, DARK, HINT_COLOUR, LIGHT, OUTLINE, Palette,
                              check_geometry)
from ui.theme_win32 import Win32

THEME_SYSTEM = "system"
THEME_LIGHT = "light"
THEME_DARK = "dark"
THEMES = (THEME_SYSTEM, THEME_LIGHT, THEME_DARK)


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


# ── State ────────────────────────────────────────────────────────────────────

_current_theme = THEME_SYSTEM
_palette: "Palette | None" = None
# Bumped on every theme change so each window is recoloured exactly once
# per theme.
_generation = 0
_hooks_installed = False
_timer: "wx.Timer | None" = None
#: {native handle: the generation it was coloured in}. By handle, not on the
#: Python object: wx makes a new one each time for a control it created itself
#: (the list of a SingleChoiceDialog), and that control would be coloured again
#: every second. _forget() drops a handle when its window is destroyed.
_themed = {}
#: {native handle: {what}}: painting already installed on that control.
_painted = {}
_win32 = Win32()


def current_theme() -> str:
    return _current_theme


def set_theme(theme) -> None:
    """Switch to `theme` and recolour every window already on screen."""
    global _current_theme, _palette, _generation
    theme = normalize_theme(theme)
    previous = _palette
    _current_theme = theme
    _palette = _win32.palette = palette_for(theme)
    if _palette is None and previous is None and not _themed:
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

    def wrap_show_modal(cls):
        if "ShowModal" not in cls.__dict__:
            return
        original = getattr(cls, "ShowModal")

        def ShowModal(self):
            if _palette is not None:
                try:
                    theme_tree(self)
                    fit_on_screen(self)
                except Exception:
                    logging.debug("[theme] ShowModal hook failed", exc_info=True)
            return original(self)

        cls.ShowModal = ShowModal

    for cls in (wx.Window, wx.TopLevelWindow, wx.Frame, wx.Dialog):
        wrap_show(cls)
    # The ready-made dialogs have a ShowModal of their own.
    for cls in (wx.Dialog, wx.SingleChoiceDialog, wx.MultiChoiceDialog, wx.TextEntryDialog,
                wx.PasswordEntryDialog, wx.NumberEntryDialog):
        wrap_show_modal(cls)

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


def _forget(event):
    event.Skip()
    try:
        hwnd = event.GetWindow().GetHandle()
    except Exception:
        return
    _themed.pop(hwnd, None)
    _painted.pop(hwnd, None)
    _win32.forget(hwnd)


def _first_time(win, what) -> bool:
    """True once per native control and *what*, for as long as it lives."""
    done = _painted.setdefault(win.GetHandle(), set())
    if what in done:
        return False
    done.add(what)
    return True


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
    hwnd = win.GetHandle()
    if force or _themed.get(hwnd) != _generation:
        if hwnd not in _themed:
            win.Bind(wx.EVT_WINDOW_DESTROY, _forget)
        _themed[hwnd] = _generation
        try:
            _theme_one(win, _palette)
        except Exception:
            logging.debug("[theme] %s not recoloured", type(win).__name__, exc_info=True)
        changed = True
    if isinstance(win, wx.RadioBox):
        return changed  # wxWidgets 3.4 gives it child buttons; theme_win32 paints them
    for child in win.GetChildren():
        if isinstance(child, wx.TopLevelWindow):
            continue  # themed on its own Show()
        if _theme_branch(child, force):
            changed = True
    return changed


def _col(value: "str | None"):
    return wx.Colour(value) if value else wx.NullColour


def _list_colour(value: "str | None", system):
    """A colour for a list or tree view. wx hands the null colour to the
    native control as black, so "Windows' own" has to be asked for by name."""
    return wx.Colour(value) if value else wx.SystemSettings.GetColour(system)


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
        win.SetBackgroundColour(_list_colour(pal.surface if pal else None, wx.SYS_COLOUR_WINDOW))
        win.SetTextColour(_list_colour(pal.text if pal else None, wx.SYS_COLOUR_WINDOWTEXT))
        # Windows' dark column headings keep black text.
        win.SetHeaderAttr(wx.ItemAttr(text, wx.NullColour, wx.NullFont) if dark else wx.ItemAttr())
        if hwnd:
            _win32.list_view(hwnd, dark)
        win.Refresh()
        return

    if isinstance(win, (wx.ListBox, wx.TreeCtrl, wx.VListBox)):
        win.SetBackgroundColour(_list_colour(pal.surface if pal else None, wx.SYS_COLOUR_WINDOW))
        win.SetForegroundColour(_list_colour(pal.text if pal else None, wx.SYS_COLOUR_WINDOWTEXT))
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
        set_radio_box_text(win, text, wx.NullColour)  # its caption; items: theme_native_buttons()
        win.Refresh()
        return

    if type(win).__name__ == "CommandLinkButton":
        win.Refresh()  # the chat header is painted by ui/wa_views/chat_header.py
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


# ── Flat buttons ─────────────────────────────────────────────────────────────

def strip_mnemonic(label: str) -> str:
    """'Re&fresh lists' -> 'Refresh lists'; '&&' stays one '&'."""
    return label.replace("&&", "\x00").replace("&", "").replace("\x00", "&")


def button_colours():
    """Button colours for the theme in use. For "system", used by the icon
    buttons only, Windows' own button pair whatever the state: other pairs
    (3DLIGHT under BTNTEXT) are unreadable in some high-contrast themes."""
    if _palette is not None:
        return BUTTON_COLOURS[_palette.dark]
    get = lambda key: wx.SystemSettings.GetColour(key).GetAsString(wx.C2S_HTML_SYNTAX)
    face, text = get(wx.SYS_COLOUR_BTNFACE), get(wx.SYS_COLOUR_BTNTEXT)
    return (face, face, face, text, text, get(wx.SYS_COLOUR_GRAYTEXT), text)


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
    ("system" leaves Windows' own drawing, except for the icon buttons of
    ui/whatsapp_layout.py): clicks, keyboard, default-button handling and what
    the screen reader reports all stay the native button's. So does the size,
    which wx works out again when the font or the label changes."""
    if not _first_time(button, "button"):
        return
    state = {"hover": False, "down": False}

    def painted():
        return _palette is not None or getattr(button, "winzapp_icon", None)

    def on_paint(event):
        if not painted():
            event.Skip()
            return
        dc = wx.PaintDC(button)
        parent = button.GetParent()
        background = parent.GetBackgroundColour() if parent else wx.Colour(button_colours()[0])
        dc.SetBackground(wx.Brush(background))
        dc.Clear()
        draw = draw_icon_button if getattr(button, "winzapp_icon", None) else draw_text_button
        draw(wx.GraphicsContext.Create(dc), dc, button, state)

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
    button.Bind(wx.EVT_ERASE_BACKGROUND, lambda e: None if painted() else e.Skip())
    button.Bind(wx.EVT_ENTER_WINDOW, set_state("hover", True))
    button.Bind(wx.EVT_LEAVE_WINDOW, set_state("hover", False))
    button.Bind(wx.EVT_LEFT_DOWN, set_state("down", True))
    button.Bind(wx.EVT_LEFT_UP, set_state("down", False))
    button.Bind(wx.EVT_SET_FOCUS, refresh)
    button.Bind(wx.EVT_KILL_FOCUS, refresh)


def draw_text_button(gc, dc, button, state):
    face, hover, pressed, border, text, disabled, ring = button_colours()
    width, height = button.GetClientSize()
    fill = pressed if state["down"] else hover if state["hover"] else face
    gc.SetBrush(wx.Brush(wx.Colour(fill)))
    gc.SetPen(wx.Pen(wx.Colour(border), 1))
    gc.DrawRoundedRectangle(0.5, 0.5, width - 1.5, height - 1.5, 7)
    if button.HasFocus():
        gc.SetBrush(wx.TRANSPARENT_BRUSH)
        gc.SetPen(wx.Pen(wx.Colour(ring), 2))
        gc.DrawRoundedRectangle(1.5, 1.5, width - 3.5, height - 3.5, 6)
    gc.Flush()
    dc.SetFont(button.GetFont())
    dc.SetTextForeground(wx.Colour(text if button.IsEnabled() else disabled))
    dc.DrawLabel(strip_mnemonic(button.GetLabel()), wx.Rect(0, 0, width, height), wx.ALIGN_CENTER)


def draw_icon_button(gc, _dc, button, state):
    """Icon buttons are round, like WhatsApp's; the primary one (new chat,
    send) is a filled green circle. Pointing at one draws a circle around it."""
    _face, hover, _pressed, border, text, disabled, ring = button_colours()
    width, height = button.GetClientSize()
    primary = getattr(button, "winzapp_icon_primary", False) and _palette is not None
    size = min(width, height) - 2
    x0, y0 = (width - size) / 2, (height - size) / 2
    pointed = state["hover"] or state["down"]
    if primary or pointed:
        gc.SetBrush(wx.Brush(wx.Colour(ring if primary else hover)))
        gc.SetPen(wx.Pen(wx.Colour(border), 1) if pointed else wx.TRANSPARENT_PEN)
        gc.DrawEllipse(x0, y0, size, size)
    if button.HasFocus():
        gc.SetBrush(wx.TRANSPARENT_BRUSH)
        gc.SetPen(wx.Pen(wx.Colour(text if primary else ring), 3))
        gc.DrawEllipse(x0 + 1, y0 + 1, size - 2, size - 2)
    glyph = icon_glyph_colour(_palette, primary, button.IsEnabled(), text, disabled)
    gc.SetFont(icon_font(max(10, round(size * 0.36))), wx.Colour(glyph))
    tw, th = gc.GetTextExtent(button.winzapp_icon)
    gc.DrawText(button.winzapp_icon, (width - tw) / 2, (height - th) / 2)
    count = getattr(button, "winzapp_badge", int)()
    if count:       # what the hidden label says: "Pinned messages (3)"
        font = wx.Font(button.GetFont())
        font.SetPixelSize(wx.Size(0, max(11, round(size * 0.32))))
        gc.SetFont(font, wx.Colour(text))
        tw, th = gc.GetTextExtent(str(count))
        gc.DrawText(str(count), x0 + size - tw, y0)


def icon_glyph_colour(palette, primary, enabled, text, disabled) -> str:
    """The icon's colour: on the green circle, white in the light theme and
    near black in the dark one, whose green is too bright for white."""
    if primary:
        return "#0B141A" if palette is not None and palette.dark else "#FFFFFF"
    return text if enabled else disabled


# ── Status bar and text fields ───────────────────────────────────────────────

def install_status_text(bar):
    """Windows writes the status bar in black whatever colour it is given,
    unreadable on the dark theme: draw its fields in the theme's text colour.
    The native bar still holds the text a screen reader asks for."""
    if not _first_time(bar, "status"):
        return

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
    if not _first_time(field, "field"):
        return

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

def install_flat_check(control):
    """Draw a check box or radio button clear and flat: a green box with a
    white tick (a green dot for a radio button) when it is on, a grey outline
    when it is off, the label in the theme's text colour.

    Only the painting changes, and only while a colour theme is active: the
    control stays a native check box / radio button, so clicking, Space,
    groups and what the screen reader reports ("checked", "not checked") are
    exactly as before."""
    if not _first_time(control, "check"):
        return
    is_radio = isinstance(control, wx.RadioButton)
    _win32.painted_checks.add(control.GetHandle())

    def on_paint(event):
        if _palette is None:
            event.Skip()
            return
        _face, _hover, _pressed, _border, text, disabled, ring = BUTTON_COLOURS[_palette.dark]
        dc = wx.PaintDC(control)
        width, height = control.GetClientSize()
        parent = control.GetParent()
        dc.SetBackground(wx.Brush(parent.GetBackgroundColour() if parent else wx.Colour(_palette.window)))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        label = strip_mnemonic(control.GetLabel())
        dc.SetFont(control.GetFont())
        tw, th = dc.GetTextExtent(label or " ")
        box, gap = check_geometry(width, height, tw)
        x0, y0 = 1, (height - box) / 2
        on = bool(control.GetValue())
        enabled = control.IsEnabled()
        accent = wx.Colour(ring if enabled else disabled)
        outline = wx.Colour(OUTLINE[_palette.dark] if enabled else disabled)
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
        gc.Flush()
        dc.SetTextForeground(wx.Colour(text if enabled else disabled))
        tx = int(x0 + box + gap)
        ty = int((height - th) / 2)
        dc.DrawText(label, tx, ty)
        if control.HasFocus():
            gc.SetBrush(wx.TRANSPARENT_BRUSH)
            gc.SetPen(wx.Pen(wx.Colour(ring), 1))
            gc.DrawRoundedRectangle(tx - 2, ty, tw + 3, th, 3)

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
