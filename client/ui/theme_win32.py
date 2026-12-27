"""The Win32 half of ui/theme.py: dark-mode switches and painted sub-windows.

Every DLL here is a private ctypes.WinDLL: prototypes set on ctypes.windll
would change every other caller in the process. Nothing in this module touches
a wx object, a name, a role or the focus.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes

from ui.theme_colours import BUTTON_COLOURS, CHIP_COLOURS, OUTLINE, check_geometry, hex_to_colorref


class Win32:
    """Windows' dark-mode switches. Every call is best effort: on a Windows
    that lacks one, the window simply keeps that part of its old look."""

    def __init__(self):
        self.ok = sys.platform == "win32"
        #: The palette in use, set by theme.set_theme(); None for "system".
        self.palette = None
        #: Handles of the check boxes and radio buttons wx paints itself
        #: (theme.install_flat_check); forget() drops them.
        self.painted_checks = set()
        self._menubar_proc = None
        self._menubars = set()
        self._brushes = {}
        self._check_proc = None
        self._check_subclassed = set()
        if not self.ok:
            return
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.gdi32 = ctypes.WinDLL("gdi32")
        self.uxtheme = ctypes.WinDLL("uxtheme")
        # EnumChildWindows/GetWindow give plain handles back.
        self.user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user32.GetWindow.restype = wintypes.HWND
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
        """The radio buttons inside every wx.RadioBox under *top_hwnd*: with
        wxWidgets 3.2 they have no wx object to bind a paint handler to, and
        with 3.4 one that wx wraps anew each time. They get the look of
        install_flat_check() through a window subclass and stay native radio
        buttons."""
        if not self.ok or not top_hwnd:
            return
        found = []
        buf = ctypes.create_unicode_buffer(32)

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(hwnd, _lparam):
            try:
                self.user32.GetClassNameW(hwnd, buf, 32)
                if buf.value.lower() == "button":
                    kind = self.user32.GetWindowLongW(hwnd, -16) & 0xF  # GWL_STYLE
                    if kind in (4, 9):  # BS_RADIOBUTTON, BS_AUTORADIOBUTTON
                        found.append(hwnd)
            except Exception:
                pass
            return True

        self.user32.EnumChildWindows(top_hwnd, visit, 0)
        for hwnd in found:
            if hwnd in self.painted_checks:
                continue  # drawn by install_flat_check()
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

    def set_margins(self, hwnd, pixels):
        if self.ok and hwnd:    # EM_SETMARGINS, left and right
            self.user32.SendMessageW(hwnd, 0xD3, 3, (pixels << 16) | pixels)

    def no_label_tips(self, hwnd):
        """A drawn list must not pop up the native text of a cut row."""
        if not self.ok or not hwnd:
            return
        # LVM_SETEXTENDEDLISTVIEWSTYLE: no LVS_EX_LABELTIP, no LVS_EX_INFOTIP...
        self.user32.SendMessageW(hwnd, 0x1036, 0x4000 | 0x0400, 0)
        # ...and its own tooltip control off (LVM_GETTOOLTIPS, TTM_ACTIVATE).
        tips = self.user32.SendMessageW(hwnd, 0x104E, 0, 0)
        if tips:
            self.user32.SendMessageW(tips, 0x0401, 0, 0)

    def is_owner_drawn(self, hwnd):
        if not self.ok or not hwnd:
            return False
        return (self.user32.GetWindowLongW(hwnd, -16) & 0xF) == 0xB  # BS_OWNERDRAW

    def forget(self, hwnd):
        """A window is gone: Windows may give its handle to another one."""
        self.painted_checks.discard(hwnd)
        self._menubars.discard(hwnd)

    # -- radio buttons inside wx.RadioBox --

    def paint_check_subwindow(self, hwnd, chip=False):
        """Paint one radio button of a wx.RadioBox; as a filter chip (a
        filled pill around its label) when *chip*."""
        if self.comctl32 is None or (hwnd in self._check_subclassed and not chip):
            return
        try:
            proc = self._check_proc or _make_check_subclass(self)
            self._check_proc = proc
            # Asked again for the same window, it only updates the last value.
            if self.comctl32.SetWindowSubclass(hwnd, proc, 0x57AA, int(chip)):
                self._check_subclassed.add(hwnd)
        except Exception:
            logging.warning("[theme] radio subclass unavailable", exc_info=True)

    def radio_items(self, box_hwnd, count):
        """The native radio buttons of a wx.RadioBox. wxWidgets 3.2 creates
        them right after the group frame, as siblings; 3.4 makes them its
        child windows. Both are looked at, children first."""
        if not (self.ok and box_hwnd):
            return []
        for first in (5, 2):    # GW_CHILD, then GW_HWNDNEXT
            found = self._radio_run(self.user32.GetWindow(box_hwnd, first), count)
            if found:
                return found
        return []

    def _radio_run(self, hwnd, count):
        found, buf = [], ctypes.create_unicode_buffer(32)
        while hwnd and len(found) < count:
            self.user32.GetClassNameW(hwnd, buf, 32)
            if buf.value.lower() != "button" or self.user32.GetWindowLongW(hwnd, -16) & 0xF not in (4, 9):
                break
            found.append(hwnd)
            hwnd = self.user32.GetWindow(hwnd, 2)  # GW_HWNDNEXT
        return found

    def paint_as_chips(self, box_hwnd, count):
        for hwnd in self.radio_items(box_hwnd, count):
            self.paint_check_subwindow(hwnd, chip=True)
            self.user32.RedrawWindow(hwnd, None, None, 0x1 | 0x4)

    # -- dark menu bar --

    def dark_menubar(self, frame, pal):
        """The menu bar is drawn by Windows outside any control colour; in
        the dark theme it is painted through the undocumented UAH messages
        that Explorer and Notepad++ use. Light and system leave it native."""
        if not self.ok or self.comctl32 is None:
            return
        hwnd = frame.GetHandle()
        if hwnd in self._menubars:
            return
        self._menubars.add(hwnd)        # one try: this is asked every second
        try:
            # One callback for every frame, kept for the life of the process:
            # freeing it while Windows is still inside it would crash.
            proc = self._menubar_proc or _make_menubar_subclass(self)
            self._menubar_proc = proc
        except Exception:
            logging.warning("[theme] menu bar subclass unavailable", exc_info=True)
            return
        if self.comctl32.SetWindowSubclass(hwnd, proc, 0x57A9, 0):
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


# WINFUNCTYPE exists on Windows only; elsewhere the type is never called.
_SUBCLASSPROC = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    ctypes.c_size_t, ctypes.c_size_t)


def _make_menubar_subclass(w):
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
        user32.FillRect(hdc, ctypes.byref(rc), w.brush(w.palette.caption))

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
        user32.FillRect(hdc, ctypes.byref(rc), w.brush(w.palette.menu_hot if hot else w.palette.caption))
        old_font = None
        font = menu_font()
        if font:
            old_font = gdi32.SelectObject(hdc, font)
        gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
        colour = "#8696A0" if disabled else w.palette.caption_text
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
            user32.FillRect(hdc, ctypes.byref(line), w.brush(w.palette.caption))
            user32.ReleaseDC(hwnd, hdc)

    @_SUBCLASSPROC
    def proc(hwnd, msg, wparam, lparam, _id, _ref):
        if w.palette is not None and w.palette.dark:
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
            w._menubars.discard(hwnd)
        return comctl.DefSubclassProc(hwnd, msg, wparam, lparam)

    return proc


class _PAINTSTRUCT(ctypes.Structure):
    _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL), ("fIncUpdate", wintypes.BOOL),
                ("rgbReserved", ctypes.c_byte * 32)]


def _make_check_subclass(w):
    """Paint a radio button of a wx.RadioBox like install_flat_check() paints
    wx's own: GDI only, since these windows have no wx object. Messages other
    than painting go through."""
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

    def paint_chip(hdc, rc, on, focused, colours):
        """A filled pill; the chosen one also has an outline, so that colour
        is not the only thing that tells it apart."""
        fill, _text, outline = CHIP_COLOURS[w.palette.dark][1 if on else 0]
        radius = rc.bottom - rc.top
        old_brush = gdi32.SelectObject(hdc, w.brush(fill))
        old_pen = gdi32.SelectObject(hdc, pen(colours[6] if focused else outline, 2 if focused or on else 1))
        gdi32.RoundRect(hdc, rc.left + 1, rc.top + 1, rc.right - 1, rc.bottom - 1, radius, radius)
        gdi32.SelectObject(hdc, old_pen)
        gdi32.SelectObject(hdc, old_brush)

    def paint_circle(hdc, x0, y0, box, on, accent, outline):
        old_pen = gdi32.SelectObject(hdc, pen(accent if on else outline, 2))
        old_brush = gdi32.SelectObject(hdc, gdi32.GetStockObject(5))  # NULL_BRUSH
        gdi32.Ellipse(hdc, x0 + 1, y0 + 1, x0 + box, y0 + box)
        if on:
            gdi32.SelectObject(hdc, gdi32.GetStockObject(8))  # NULL_PEN
            gdi32.SelectObject(hdc, w.brush(accent))
            inset = box // 4 + 1
            gdi32.Ellipse(hdc, x0 + inset, y0 + inset, x0 + box - inset + 1, y0 + box - inset + 1)
        gdi32.SelectObject(hdc, old_pen)
        gdi32.SelectObject(hdc, old_brush)

    def paint(hwnd, chip):
        pal = w.palette
        colours = BUTTON_COLOURS[pal.dark]
        _face, _hover, _pressed, _border, text, disabled, ring = colours
        ps = _PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        old_font = None
        try:
            rc = wintypes.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rc))
            user32.FillRect(hdc, ctypes.byref(rc), w.brush(pal.window))
            enabled = not user32.GetWindowLongW(hwnd, -16) & 0x08000000  # WS_DISABLED
            on = user32.SendMessageW(hwnd, 0x00F0, 0, 0) == 1  # BM_GETCHECK
            focused = user32.GetFocus() == hwnd
            font = user32.SendMessageW(hwnd, 0x0031, 0, 0)  # WM_GETFONT
            old_font = gdi32.SelectObject(hdc, font) if font else None
            buf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, buf, 512)
            gdi32.SetBkMode(hdc, 1)
            if chip:
                paint_chip(hdc, rc, on, focused, colours)
                label = CHIP_COLOURS[pal.dark][1 if on else 0][1]
                gdi32.SetTextColor(hdc, hex_to_colorref(label if enabled else disabled))
                # DT_CENTER | DT_SINGLELINE | DT_VCENTER | DT_HIDEPREFIX | DT_END_ELLIPSIS
                user32.DrawTextW(hdc, buf.value, -1, ctypes.byref(rc), 0x1 | 0x20 | 0x4 | 0x100000 | 0x8000)
                return
            measured = wintypes.RECT()
            # DT_CALCRECT | DT_SINGLELINE | DT_HIDEPREFIX
            user32.DrawTextW(hdc, buf.value, -1, ctypes.byref(measured), 0x400 | 0x20 | 0x100000)
            height = rc.bottom - rc.top
            box, gap = check_geometry(rc.right, height, measured.right)
            paint_circle(hdc, 1, (height - box) // 2, box, on,
                         ring if enabled else disabled,
                         OUTLINE[pal.dark] if enabled else disabled)
            gdi32.SetTextColor(hdc, hex_to_colorref(text if enabled else disabled))
            trc = wintypes.RECT(1 + box + gap, 0, rc.right, rc.bottom)
            # DT_SINGLELINE | DT_VCENTER | DT_HIDEPREFIX | DT_END_ELLIPSIS
            user32.DrawTextW(hdc, buf.value, -1, ctypes.byref(trc), 0x20 | 0x4 | 0x100000 | 0x8000)
            if focused:
                frc = wintypes.RECT(trc.left - 2, trc.top, trc.right, trc.bottom)
                user32.FrameRect(hdc, ctypes.byref(frc), w.brush(ring))
        finally:
            if old_font:
                gdi32.SelectObject(hdc, old_font)
            user32.EndPaint(hwnd, ctypes.byref(ps))

    repaint_after = {0x00F1, 0x00F3, 0x0007, 0x0008, 0x000A, 0x000C, 0x0201, 0x0202, 0x0101, 0x0100}

    @_SUBCLASSPROC
    def proc(hwnd, msg, wparam, lparam, _id, chip):
        if w.palette is not None:
            try:
                if msg == 0x000F:  # WM_PAINT
                    paint(hwnd, bool(chip))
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
