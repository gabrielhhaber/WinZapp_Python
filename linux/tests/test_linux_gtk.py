"""Real GTK widgets, never shown. CI only (--run-wx-gui, under xvfb): a local
run skips the whole module, so no window is ever created on a desktop.
"""

import ctypes
import os
import sys

import pytest
import wx

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(ROOT, "linux"), os.path.join(ROOT, "client")]


@pytest.fixture
def frame(request):
    if not sys.platform.startswith("linux") or not request.config.getoption("--run-wx-gui"):
        pytest.skip("needs real GTK widgets: CI only")
    app = wx.GetApp() or wx.App()
    window = wx.Frame(None)
    yield window
    window.Destroy()
    app.ProcessPendingEvents()


def test_the_list_stand_in_holds_rows_and_reports_selection(frame):
    from winzapp_linux.listctrl_linux import LinuxListCtrl
    ctrl = LinuxListCtrl(frame, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
    ctrl.InsertColumn(0, "Name")
    selected = []
    ctrl.Bind(wx.EVT_LIST_ITEM_SELECTED, lambda e: selected.append(e.GetIndex()))
    ctrl.Append(["Ana", "10:00"])
    ctrl.Append(["Bia"])
    ctrl.Select(1)
    assert [ctrl.GetString(0), ctrl.GetString(1)] == ["Ana, 10:00", "Bia"]
    assert selected == [1] and ctrl.GetFocusedItem() == 1
    ctrl.DeleteItem(0)
    assert ctrl.GetItemCount() == 1 and ctrl.GetString(ctrl.GetFirstSelected()) == "Bia"


def test_a_name_reaches_atk(frame):
    from winzapp_linux import accessibility_linux as a11y
    field = wx.TextCtrl(frame)
    handle = a11y.gtk_widget(field)
    a11y.set_atk_text(handle, "Search conversations", "Ctrl+F")
    get_widget = a11y._load_atk()[0]
    get_name = ctypes.CDLL("libatk-1.0.so.0").atk_object_get_name
    get_name.argtypes, get_name.restype = [ctypes.c_void_p], ctypes.c_char_p
    assert get_name(get_widget(handle)) == b"Search conversations"


def test_a_list_name_reaches_the_widget_that_takes_focus(frame):
    from winzapp_linux import accessibility_linux as a11y
    from winzapp_linux.listctrl_linux import LinuxListCtrl
    ctrl = LinuxListCtrl(frame, style=wx.LC_REPORT)
    ctrl.Append(["Ana"])
    ctrl.InsertItem(0, "Bia")  # a multiple-selection list must not assert
    ctrl.DeleteItem(0)
    a11y.set_atk_text(a11y.gtk_widget(ctrl), "Conversations", "")
    inner = a11y._inner_widget(a11y.gtk_widget(ctrl))
    assert inner
    get_name = ctypes.CDLL("libatk-1.0.so.0").atk_object_get_name
    get_name.argtypes, get_name.restype = [ctypes.c_void_p], ctypes.c_char_p
    assert get_name(a11y._load_atk()[0](inner)) == b"Conversations"
