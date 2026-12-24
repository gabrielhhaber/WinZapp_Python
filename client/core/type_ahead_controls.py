"""The list controls WinZapp builds its UI with: each has multi-letter
type-ahead (core/combo_search.py). Use these instead of the wx classes;
tests/test_type_ahead_controls.py rejects a direct wx.ListBox,
wx.CheckListBox, wx.Choice or wx.ComboBox, unless that line carries
"# no type-ahead: <reason>" (lists of messages, mention lists)."""

import sys

import wx

from core.combo_search import bind_incremental_search


class TypeAheadListBox(wx.ListBox):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        bind_incremental_search(self)


class TypeAheadCheckListBox(wx.CheckListBox):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        bind_incremental_search(self)


class TypeAheadChoice(wx.Choice):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        bind_incremental_search(self)

    def is_dropped_down(self) -> bool:
        """Whether its list is open, so Enter only chooses (wx does not tell)."""
        if sys.platform != "win32":
            return False
        import ctypes
        from ctypes import wintypes
        CB_GETDROPPEDSTATE = 0x0157
        return bool(ctypes.windll.user32.SendMessageW(
            wintypes.HWND(self.GetHandle()), CB_GETDROPPEDSTATE, 0, 0))


class TypeAheadComboBox(wx.ComboBox):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # An editable combo box takes typed letters as its text.
        if self.HasFlag(wx.CB_READONLY):
            bind_incremental_search(self)


def set_items(control, labels) -> bool:
    """`control.Set(labels)`, skipped when it holds exactly those already.

    Settings fills some lists while building a page and again while loading
    its values; each Set() of a few dozen items cost 20 ms or more on a busy
    UI thread. Skipping keeps the current selection, so the caller selects
    what it wants afterwards either way. True when the list was replaced."""
    labels = list(labels)
    if control.GetCount() == len(labels) and list(control.GetStrings()) == labels:
        return False
    control.Set(labels)
    return True
