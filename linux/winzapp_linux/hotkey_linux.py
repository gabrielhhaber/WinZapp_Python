"""Linux hotkey capture and global-hotkey compatibility.

On Windows WinZapp registers system-wide shortcuts with RegisterHotKey.
On Linux:
- Wayland intentionally forbids applications from silently grabbing global
  keys; users can bind a desktop shortcut to re-run WinZapp (which activates
  the running instance via IPC).
- On X11, global grabs require libx11/XGrabKey (not always available inside
  sandboxes), so LinuxHotkeyManager logs cleanly and no-ops instead of
  calling ctypes.windll.user32.
- The Settings hotkey capture field records wxGTK keycodes in WinZapp's
  standard (vk, mod) representation so settings stay portable.
"""

import logging

import wx

_MOD_ALT, _MOD_CONTROL, _MOD_SHIFT, _MOD_WIN = 0x0001, 0x0002, 0x0004, 0x0008

_WXK_TO_VK = {
    wx.WXK_BACK: 0x08, wx.WXK_TAB: 0x09, wx.WXK_RETURN: 0x0D, wx.WXK_ESCAPE: 0x1B,
    wx.WXK_SPACE: 0x20, wx.WXK_PAGEUP: 0x21, wx.WXK_PAGEDOWN: 0x22, wx.WXK_END: 0x23,
    wx.WXK_HOME: 0x24, wx.WXK_LEFT: 0x25, wx.WXK_UP: 0x26, wx.WXK_RIGHT: 0x27,
    wx.WXK_DOWN: 0x28, wx.WXK_DELETE: 0x2E,
}


def wx_keycode_to_vk(code):
    if code in _WXK_TO_VK:
        return _WXK_TO_VK[code]
    if wx.WXK_F1 <= code <= wx.WXK_F12:
        return 0x70 + (code - wx.WXK_F1)
    if 32 < code < 127:
        ch = chr(code).upper()
        if ch.isalnum():
            return ord(ch)
    return 0


class LinuxHotkeyManager:
    """Safe drop-in for win32_helpers._HotkeyManager on Linux."""

    def __init__(self, vk, mod, callback, *, retry_seconds=None):
        self._vk = vk
        self._mod = mod
        self._callback = callback
        logging.info(
            "[hotkey_linux] global hotkey registration (vk=%#x mod=%#x) is handled "
            "by desktop shortcuts on Linux/Wayland; bind your launcher command to raise WinZapp",
            vk, mod,
        )

    def stop(self, wait=False):
        pass


def _capture_key_down(self, event):
    code = event.GetKeyCode()
    if code == wx.WXK_TAB:
        event.Skip()
        return
    if code in (wx.WXK_SHIFT, wx.WXK_ALT, wx.WXK_CONTROL, wx.WXK_RAW_CONTROL,
                wx.WXK_COMMAND, wx.WXK_WINDOWS_LEFT, wx.WXK_WINDOWS_RIGHT):
        event.Skip()
        return
    if code in (wx.WXK_DELETE, wx.WXK_BACK) and not event.HasAnyModifiers():
        self._vk = 0
        self._mod = 0
        self.SetValue("")
        return
    mod = 0
    if event.ControlDown():
        mod |= _MOD_CONTROL
    if event.AltDown():
        mod |= _MOD_ALT
    if event.ShiftDown():
        mod |= _MOD_SHIFT
    if event.MetaDown():
        mod |= _MOD_WIN
    if not (mod & (_MOD_CONTROL | _MOD_ALT)):
        return
    vk = wx_keycode_to_vk(code)
    if not vk:
        return
    self._vk, self._mod = vk, mod
    from main_window import win32_helpers
    self.SetValue(win32_helpers._vk_mod_to_str(vk, mod))


def toggle_window_from_hotkey(self):
    if self.IsShown() and self.IsActive():
        self.hide_to_tray()
    else:
        self.restore_window()


def install():
    from main_window import win32_helpers, window_chrome, window_lifecycle
    win32_helpers._HotkeyManager = LinuxHotkeyManager
    window_chrome._HotkeyManager = LinuxHotkeyManager
    window_lifecycle.WindowLifecycleMixin.toggle_window_from_hotkey = toggle_window_from_hotkey
    from ui.dialogs import settings_dialog
    settings_dialog._HotkeyCapture._on_key_down = _capture_key_down
