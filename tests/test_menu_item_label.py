"""The text of a menu item as Windows has it, which is what a screen reader reads
(ui/shortcut_bindings.py, write_item_label): wxWidgets 3.4 respells shortcuts."""
import ctypes
import sys

import pytest

from tests.conftest import destroy_now, hidden_frame
from ui.shortcut_bindings import write_item_label

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows menus')


def test_windows_menu_text_keeps_the_order_of_the_modifiers(wx_app):
    """What a screen reader reads, on any version of wxWidgets."""
    import wx
    user32 = ctypes.WinDLL('user32')
    user32.GetMenu.argtypes, user32.GetMenu.restype = [ctypes.c_void_p], ctypes.c_void_p
    user32.GetSubMenu.argtypes, user32.GetSubMenu.restype = [ctypes.c_void_p, ctypes.c_int], ctypes.c_void_p
    user32.GetMenuStringW.argtypes = [
        ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_uint]
    frame = hidden_frame()
    try:
        bar, menu = wx.MenuBar(), wx.Menu()
        item = menu.Append(wx.ID_ANY, 'Mute\tCtrl+Alt+Shift+F9')
        bar.Append(menu, 'File')
        frame.SetMenuBar(bar)
        write_item_label(item, item.GetItemLabel())
        text = ctypes.create_unicode_buffer(100)
        user32.GetMenuStringW(user32.GetSubMenu(user32.GetMenu(frame.GetHandle()), 0), 0, text, 100, 0x400)
        assert text.value == 'Mute\tCtrl+Alt+Shift+F9'
        assert item.GetAccel().GetFlags() == wx.ACCEL_CTRL | wx.ACCEL_ALT | wx.ACCEL_SHIFT
    finally:
        destroy_now(frame)
