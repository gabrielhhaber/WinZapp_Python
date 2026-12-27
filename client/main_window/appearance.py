"""AppearanceMixin — part of MainWindow (see main_window/__init__.py).

Settings > Interface > Appearance: follow Windows, light or dark (issue #1063).
The rules and the walk over the native controls are in core/appearance.py and
its Windows half in core/appearance_windows.py; this mixin owns the saved
value, the windows it is applied to and the reaction to Windows changing.

Windows opened later get the appearance when they are shown: one EVT_SHOW
handler on the application sees every top-level window as it appears (the same
reason as main_window/font_scale.py). In light mode, with nothing ever painted
dark, that handler returns at once and nothing is changed anywhere.

"WhatsApp-style layout" (off by default) hands the colours to ui/theme.py and
the arrangement of the main window to ui/whatsapp_layout.py. The sizers it
rebuilds are not put back while the app runs, so once it is on it stays on
until WinZapp restarts. If it cannot be drawn, the plain window and its own
light or dark colours come back for the rest of the run.
"""

import logging
import sys

import wx

from core import appearance
from core import appearance_windows


class AppearanceMixin:
    def install_appearance(self):
        """Once, after the window is built: follow every window that is shown
        and Windows' own switch between light and dark, and apply the saved mode."""
        app = wx.GetApp()
        if app is not None and not getattr(self, "_appearance_hooked", False):
            app.Bind(wx.EVT_SHOW, self._on_appearance_show)
            self.Bind(wx.EVT_SYS_COLOUR_CHANGED, self._on_appearance_system_changed)
            self._appearance_native = appearance_windows.WindowsNative()
            self._appearance_hooked = True
        self.apply_appearance()

    def install_visual_layout(self):
        """Once, right before the window is shown, when every panel exists."""
        self._visual_layout_ready = True
        if not self._apply_visual_layout() and getattr(self, "_visual_layout_failed", False):
            self.apply_appearance()

    def _apply_visual_layout(self):
        """Draw the WhatsApp-style layout if it is chosen; True while it is on."""
        if getattr(self, "_visual_layout_failed", False):
            return False
        if not getattr(self, "_visual_layout_active", False):
            if sys.platform != "win32" or not appearance.wants_visual_layout(self.settings):
                return False
            if not getattr(self, "_visual_layout_ready", False):
                return True     # install_visual_layout() draws it
        try:
            from ui import theme, whatsapp_layout
            if getattr(self, "_appearance_active", False):
                # Dark mode painted these windows: give their colours back first.
                self._appearance_active = False
                self._paint_all_windows(False)
            self._visual_layout_active = True
            wanted = appearance.visual_theme(
                self._appearance_is_dark(), appearance_windows.high_contrast_on())
            # "system" again and again: one high-contrast theme may have
            # replaced another, and lists hold the colours they were given.
            if wanted != theme.current_theme() or wanted == theme.THEME_SYSTEM:
                theme.set_theme(wanted)
            whatsapp_layout.apply_for_current_theme(self)
        except Exception:
            logging.exception("[appearance] the WhatsApp-style layout failed")
            self._visual_layout_active = False
            self._visual_layout_failed = True
            self._leave_visual_theme()
            return False
        return True

    def _leave_visual_theme(self):
        """Windows' own colours again, after a layout that failed."""
        try:
            from ui import theme
            theme.set_theme("system")
        except Exception:
            logging.exception("[appearance] the layout's colours were not removed")

    def _paint_all_windows(self, dark):
        for window in list(wx.GetTopLevelWindows()):
            try:
                self._paint_window(window, dark)
            except RuntimeError:     # destroyed while being walked
                continue
            except Exception:
                logging.exception("[appearance] painting a window failed")

    def refresh_visual_layout(self):
        """After the font size or the language changed: the parts of the
        layout that are not native controls. Nothing while it is off."""
        if getattr(self, "_visual_layout_active", False) and not self._apply_visual_layout():
            self.apply_appearance()     # it failed: the plain window's colours

    def visual_layout_off_needs_restart(self):
        """True when the layout was turned off while it is drawn: the rebuilt
        window is not put back while the app runs."""
        return (bool(getattr(self, "_visual_layout_active", False))
                and not appearance.wants_visual_layout(self.settings))

    def _appearance_is_dark(self):
        return appearance.wants_dark(
            appearance.mode_of(self.settings),
            appearance_windows.system_is_dark(),
            appearance_windows.high_contrast_on())

    def _paint_window(self, window, dark):
        appearance.apply_appearance(
            window, dark, wx.Colour, wx.NullColour,
            getattr(self, "_appearance_native", None))

    def paint_built_controls(self, window):
        """Controls were just made in *window*, part of a window already on
        screen (a Settings page): they inherited its white text and nothing else
        of the dark appearance. ui/theme.py finds new controls by itself."""
        if getattr(self, "_visual_layout_active", False) or not self._appearance_is_dark():
            return
        try:
            self._paint_window(window, True)
        except Exception:
            logging.exception("[appearance] painting new controls failed")

    def _on_appearance_show(self, event):
        event.Skip()
        try:
            window = event.GetEventObject()
            if not event.IsShown() or window is None or not window.IsTopLevel():
                return
            if getattr(self, "_visual_layout_active", False):
                return      # ui/theme.py colours windows as they are shown
            dark = self._appearance_is_dark()
            if not dark and not getattr(self, "_appearance_active", False):
                return
            self._paint_window(window, dark)
        except Exception:
            logging.exception("[appearance] painting a window that was just shown failed")

    def _on_appearance_system_changed(self, event):
        event.Skip()
        # Also in explicit dark mode: a high-contrast theme switched on while
        # the app runs must win (core/appearance.py).
        wx.CallAfter(self.apply_appearance)

    def apply_appearance(self):
        """Give every window that exists now the saved appearance."""
        if self._apply_visual_layout():
            return
        dark = self._appearance_is_dark()
        if not dark and not getattr(self, "_appearance_active", False):
            return      # never dark in this run: not even a walk over the controls
        self._appearance_active = dark
        self._paint_all_windows(dark)
