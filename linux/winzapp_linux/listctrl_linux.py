"""Orca-visible stand-in for wx.ListCtrl on Linux.

wxGTK's wx.ListCtrl is custom-drawn and Orca reads nothing in it; wx.ListBox
is a GtkTreeView, which it does read. The list itself is
ui/listbox_list_ctrl.py, shared with the macOS layer.
"""

import wx

from ui.listbox_list_ctrl import ListBoxListCtrl


class LinuxListCtrl(ListBoxListCtrl):
    pass


def install():
    wx.ListCtrl = LinuxListCtrl
