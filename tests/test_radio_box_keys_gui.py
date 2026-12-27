"""Alt+letter and Tab on a wx.RadioBox, asked of Windows itself.

Since wxWidgets 3.3 the options are children of the group frame, where 3.2 had
them beside it. Who matches the letter of the caption is Windows, so only a real
dialog tells that it reaches the option that is selected, without choosing
another (ui/system_accessible.py). The keys go through the message queue, so
through everything wx does with them.

Creates a REAL top-level wx dialog, so it only runs in CI: see the wxgui marker
in pytest.ini.
"""
import ctypes
import sys
from ctypes import wintypes

import pytest
import wx

from tests.conftest import destroy_now
from ui import system_accessible

pytestmark = [
    pytest.mark.wxgui,
    pytest.mark.skipif(sys.platform != "win32", reason="Windows dialog keys")]

WM_KEYDOWN = 0x0100
WM_SYSCHAR = 0x0106
VK_TAB = 0x09
ALT_HELD = 0x20000000
OPTIONS = ["All", "Some", "None"]


@pytest.fixture
def dialog(wx_app):
    dialog = wx.Dialog(None, title="Options")
    panel = wx.Panel(dialog)
    dialog.before = wx.TextCtrl(panel, value="(before)")
    dialog.box = wx.RadioBox(panel, label="&Background content", choices=OPTIONS)
    dialog.label = wx.StaticText(panel, label="&Next field")
    dialog.after = wx.TextCtrl(panel, value="(after)")
    dialog.events = []
    dialog.box.Bind(wx.EVT_RADIOBOX, lambda event: dialog.events.append(event.GetSelection()))
    sizer = wx.BoxSizer(wx.VERTICAL)
    for control in (dialog.before, dialog.box, dialog.label, dialog.after):
        sizer.Add(control)
    panel.SetSizerAndFit(sizer)
    dialog.Fit()
    if system_accessible.needed():
        system_accessible.update_window(dialog)
    dialog.Show()
    dialog.before.SetFocus()
    assert dialog.before.HasFocus(), "the dialog never got the keyboard"
    yield dialog
    destroy_now(dialog)


def _user32():
    user32 = ctypes.WinDLL("user32")
    user32.GetFocus.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_wchar_p]
    return user32


def _focused():
    """Text of the window that has the keyboard, asked of Windows: on 3.2
    FindFocus() is the box, on 3.4 the option."""
    user32 = _user32()
    text = ctypes.create_unicode_buffer(64)
    user32.SendMessageW(user32.GetFocus(), 0x0D, 64, text)      # WM_GETTEXT
    return text.value


def _press(message, key, state=0):
    """Post the key and let wx's own loop handle what is in the queue."""
    user32 = _user32()
    assert user32.PostMessageW(user32.GetFocus(), message, key, state | 1)
    loop = wx.GUIEventLoop()
    activator = wx.EventLoopActivator(loop)
    try:
        for _ in range(200):
            if not loop.Pending():
                break
            loop.Dispatch()
    finally:
        del activator


def _alt(letter):
    _press(WM_SYSCHAR, ord(letter), ALT_HELD)


@pytest.mark.parametrize("start", ["before", "after", "box"])
@pytest.mark.parametrize("selected", [0, 1, 2])
def test_the_letter_of_the_caption_reaches_the_selected_option(dialog, selected, start):
    dialog.box.SetSelection(selected)
    getattr(dialog, start).SetFocus()
    _alt("b")
    assert (_focused(), dialog.box.GetSelection(), dialog.events) == (
        OPTIONS[selected], selected, [])


def test_the_letter_after_the_choice_changed_reaches_the_new_one(dialog):
    _alt("b")
    dialog.after.SetFocus()
    dialog.box.SetSelection(2)
    _alt("b")
    assert (_focused(), dialog.events) == ("None", [])


def test_the_letter_of_another_control_works_from_inside_the_box(dialog):
    dialog.box.SetFocus()
    assert _focused() == "All"
    _alt("n")
    assert (_focused(), dialog.box.GetSelection(), dialog.events) == ("(after)", 0, [])


def test_tab_stops_once_in_the_box_on_the_selected_option(dialog):
    dialog.box.SetSelection(1)
    _press(WM_KEYDOWN, VK_TAB)
    assert _focused() == "Some"
    _press(WM_KEYDOWN, VK_TAB)
    assert _focused() == "(after)"
    dialog.after.Navigate(wx.NavigationKeyEvent.IsBackward | wx.NavigationKeyEvent.FromTab)
    assert _focused() == "Some"
    assert (dialog.box.GetSelection(), dialog.events) == (1, [])


def test_moving_on_as_a_button_that_hides_does_keeps_the_choice(dialog):
    """ui/optional_button.py."""
    dialog.box.SetSelection(2)
    dialog.before.Navigate(wx.NavigationKeyEvent.IsForward | wx.NavigationKeyEvent.FromTab)
    assert (_focused(), dialog.box.GetSelection(), dialog.events) == ("None", 2, [])
