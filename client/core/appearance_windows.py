"""The Windows side of dark mode (core/appearance.py): what colours alone cannot
reach. Every call is guarded: off Windows, or on a Windows build without the
call, it does nothing and the colours from core/appearance.py still apply."""

import logging
import sys

_IS_WINDOWS = sys.platform == "win32"

#: DWMWA_USE_IMMERSIVE_DARK_MODE: 20 from Windows 10 20H1, 19 before it.
_DWMWA_DARK_TITLE_BAR = (20, 19)
_SPI_GETHIGHCONTRAST = 0x0042
_HCF_HIGHCONTRASTON = 0x00000001
#: uxtheme.dll's unnamed export 135, SetPreferredAppMode (dark menus, scroll bars).
_PREFERRED_APP_MODE_ORDINAL = 135
_APP_MODE_DEFAULT, _APP_MODE_FORCE_DARK, _APP_MODE_FORCE_LIGHT = 0, 2, 3
_PERSONALIZE_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


def system_is_dark() -> bool:
    """Windows' "choose your default app mode" is Dark."""
    if not _IS_WINDOWS:
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PERSONALIZE_KEY) as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def high_contrast_on() -> bool:
    """A Windows high-contrast theme is active."""
    if not _IS_WINDOWS:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class HIGHCONTRAST(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwFlags", wintypes.DWORD),
                        ("lpszDefaultScheme", wintypes.LPWSTR)]

        info = HIGHCONTRAST(ctypes.sizeof(HIGHCONTRAST), 0, None)
        ok = ctypes.windll.user32.SystemParametersInfoW(
            _SPI_GETHIGHCONTRAST, ctypes.sizeof(info), ctypes.byref(info), 0)
        return bool(ok) and bool(info.dwFlags & _HCF_HIGHCONTRASTON)
    except Exception:
        return False


class WindowsNative:
    """Dark title bars, dark native controls and dark menus."""

    def __init__(self):
        self._app_mode = _APP_MODE_DEFAULT

    def _set_app_mode(self, dark):
        wanted = _APP_MODE_FORCE_DARK if dark else _APP_MODE_FORCE_LIGHT
        if wanted == self._app_mode or (not dark and self._app_mode == _APP_MODE_DEFAULT):
            return
        try:
            import ctypes
            uxtheme = ctypes.WinDLL("uxtheme")
            set_mode = uxtheme[_PREFERRED_APP_MODE_ORDINAL]
            set_mode.argtypes = [ctypes.c_int]
            set_mode(wanted)
            self._app_mode = wanted
        except Exception:
            logging.debug("[appearance] SetPreferredAppMode unavailable", exc_info=True)

    def light_colours(self, window):
        """Windows' own (background, text) for a list or tree view, None for
        the rest: wxMSW hands the null colour to these two as black, so going
        back to light left their rows black on black."""
        if not _IS_WINDOWS or not any(
                cls.__name__ in ("ListCtrl", "TreeCtrl") for cls in type(window).__mro__):
            return None
        import wx
        return (wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOW),
                wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOWTEXT))

    def control(self, window, dark):
        if not _IS_WINDOWS:
            return
        try:
            import ctypes
            handle = window.GetHandle()
            if not handle:
                return
            ctypes.windll.uxtheme.SetWindowTheme(
                ctypes.c_void_p(handle), "DarkMode_Explorer" if dark else None, None)
        except Exception:
            logging.debug("[appearance] SetWindowTheme failed", exc_info=True)

    def top_level(self, window, dark):
        if not _IS_WINDOWS or not window.IsTopLevel():
            return
        self._set_app_mode(dark)
        try:
            import ctypes
            value = ctypes.c_int(1 if dark else 0)
            for attribute in _DWMWA_DARK_TITLE_BAR:
                done = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    ctypes.c_void_p(window.GetHandle()), attribute,
                    ctypes.byref(value), ctypes.sizeof(value))
                if done == 0:
                    break
        except Exception:
            logging.debug("[appearance] dark title bar failed", exc_info=True)
