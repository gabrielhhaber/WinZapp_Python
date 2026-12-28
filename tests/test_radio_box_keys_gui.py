"""Tab and Alt+letter around a wx.RadioBox, asked of Windows itself.

Since wxWidgets 3.3 the options are children of the group frame, where 3.2 had
them beside it, so only a real dialog tells that the keyboard still gets in and
out. The keys go through the message queue, so through everything wx does with
them.

The letter of the box's own caption moves nothing by itself, with 3.4.0 as with
3.2.8 (measured in CI on both, 2026-12-27): ui/radio_box_letters.py does it, and
only here is it known that Windows really asks the window for a menu with it.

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

WM_KEYDOWN = 0x0100
WM_SYSCHAR = 0x0106
VK_TAB = 0x09
ALT_HELD = 0x20000000
OPTIONS = ["All", "Some", "None"]


def _fill(window, panel):
    window.before = wx.TextCtrl(panel, value="(before)")
    window.box = wx.RadioBox(panel, label="&Background content", choices=OPTIONS)
    window.label = wx.StaticText(panel, label="&Next field")
    window.after = wx.TextCtrl(panel, value="(after)")
    window.lines = wx.TextCtrl(panel, style=wx.TE_MULTILINE)
    window.number = wx.SpinCtrl(panel, min=1, max=9)
    window.check = wx.CheckBox(panel, label="Check")
    window.list = wx.ListBox(panel, choices=["one"])
    window.button = wx.Button(panel, label="Button")
    window.other = wx.RadioBox(panel, label="&Other group", choices=OPTIONS)
    window.events = []
    window.box.Bind(wx.EVT_RADIOBOX, lambda event: window.events.append(event.GetSelection()))
    sizer = wx.BoxSizer(wx.VERTICAL)
    for control in panel.GetChildren():
        sizer.Add(control)
    panel.SetSizerAndFit(sizer)


@pytest.fixture
def dialog(wx_app):
    dialog = wx.Dialog(None, title="Options")
    panel = wx.Panel(dialog)
    _fill(dialog, panel)
    dialog.Fit()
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


@pytest.mark.parametrize("start", ["before", "box"])
def test_the_letter_of_another_control_works_past_and_from_inside_the_box(dialog, start):
    dialog.box.SetSelection(1)
    getattr(dialog, start).SetFocus()
    _alt("n")
    assert (_focused(), dialog.box.GetSelection(), dialog.events) == ("(after)", 1, [])


@pytest.fixture
def letters(wx_app):
    from ui import radio_box_letters as rbl
    assert rbl.install(wx_app)
    yield
    wx_app.Unbind(wx.EVT_SHOW, handler=rbl._on_show)
    wx_app.Unbind(wx.EVT_CHILD_FOCUS, handler=rbl._on_child_focus)


@pytest.fixture
def frame(letters):
    """As the main window: panels in a frame with a menu bar."""
    frame = wx.Frame(None, title="Main")
    bar = wx.MenuBar()
    bar.Append(wx.Menu(), "&File")
    frame.SetMenuBar(bar)
    panel = wx.Panel(wx.Panel(frame))
    _fill(frame, panel)
    outer = wx.BoxSizer(wx.VERTICAL)
    outer.Add(panel)
    panel.GetParent().SetSizerAndFit(outer)
    frame.Fit()
    frame.Show()
    frame.before.SetFocus()
    assert frame.before.HasFocus(), "the frame never got the keyboard"
    yield frame
    destroy_now(frame)


STARTS = ["before", "after", "lines", "number", "check", "list", "button", "other"]


def _reach_the_box(window, start):
    window.box.SetSelection(1)
    getattr(window, start).SetFocus()
    _alt("b")
    assert (_focused(), window.box.GetSelection(), window.events) == ("Some", 1, [])


@pytest.mark.parametrize("start", STARTS)
def test_the_letter_of_the_caption_goes_to_the_chosen_option(letters, dialog, start):
    _reach_the_box(dialog, start)


@pytest.mark.parametrize("start", STARTS)
def test_it_does_in_a_frame_with_menus_too(frame, start):
    _reach_the_box(frame, start)


def test_a_control_with_the_same_letter_comes_first(letters, dialog):
    """What Windows finds by itself is never taken from it."""
    dialog.label.SetLabel("&Beside")
    dialog.before.SetFocus()
    _alt("b")
    assert _focused() == "(after)"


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
