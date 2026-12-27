"""Alt+letter and Tab on a wx.RadioBox, asked of Windows itself.

wxWidgets 3.4 makes the options children of the group frame, where 3.2 had them
beside it. The letter of the caption is matched by Windows (IsDialogMessage), so
only a real dialog tells whether it still finds them, and lands on the option
that is selected without choosing another.

Creates a REAL top-level wx dialog, so it only runs in CI: see the wxgui marker
in pytest.ini.
"""
import ctypes
import sys
from ctypes import wintypes

import pytest
import wx

from tests.conftest import destroy_now

pytestmark = [
    pytest.mark.wxgui,
    pytest.mark.skipif(sys.platform != "win32", reason="Windows dialog keys")]

WM_SYSCHAR = 0x0106
ALT_HELD = 0x20000000


@pytest.fixture
def dialog(wx_app):
    dialog = wx.Dialog(None, title="Options")
    panel = wx.Panel(dialog)
    dialog.before = wx.TextCtrl(panel)
    dialog.box = wx.RadioBox(panel, label="&Background content", choices=["All", "Some", "None"])
    dialog.after = wx.TextCtrl(panel)
    dialog.events = []
    dialog.box.Bind(wx.EVT_RADIOBOX, lambda event: dialog.events.append(event.GetSelection()))
    sizer = wx.BoxSizer(wx.VERTICAL)
    for control in (dialog.before, dialog.box, dialog.after):
        sizer.Add(control)
    panel.SetSizerAndFit(sizer)
    dialog.Fit()
    dialog.Show()
    dialog.before.SetFocus()
    yield dialog
    destroy_now(dialog)


def _option_with_focus(dialog):
    """Label of the option that has the keyboard, by its window handle: on 3.2
    FindFocus() is the box, on 3.4 the button."""
    user32 = ctypes.WinDLL("user32")
    user32.GetFocus.restype = wintypes.HWND
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    text = ctypes.create_unicode_buffer(64)
    user32.GetWindowTextW(user32.GetFocus(), text, 64)
    return text.value


def _press_alt(dialog, letter):
    user32 = ctypes.WinDLL("user32")
    user32.GetFocus.restype = wintypes.HWND
    user32.IsDialogMessageW.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.MSG)]
    message = wintypes.MSG(hWnd=user32.GetFocus(), message=WM_SYSCHAR,
                           wParam=ord(letter), lParam=ALT_HELD | 1)
    return bool(user32.IsDialogMessageW(dialog.GetHandle(), ctypes.byref(message)))


@pytest.mark.parametrize("selected", [0, 1, 2])
def test_the_letter_of_the_caption_reaches_the_selected_option(dialog, selected):
    dialog.box.SetSelection(selected)
    assert dialog.before.HasFocus(), "the dialog never got the keyboard"
    assert _press_alt(dialog, "b"), "Windows found no control for the letter"
    assert (_option_with_focus(dialog), dialog.box.GetSelection(), dialog.events) == (
        ["All", "Some", "None"][selected], selected, [])


def test_tab_stops_once_in_the_box_and_goes_on(dialog):
    dialog.box.SetSelection(1)
    dialog.before.Navigate()
    assert _option_with_focus(dialog) == "Some"
    wx.Window.FindFocus().Navigate()
    assert dialog.after.HasFocus()
    dialog.after.Navigate(wx.NavigationKeyEvent.IsBackward)
    assert _option_with_focus(dialog) == "Some"
    assert dialog.box.GetSelection() == 1 and dialog.events == []
