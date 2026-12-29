"""The ListBox-backed list the macOS and Linux layers put in wx.ListCtrl's place.

Unbound methods on a plain stub: no widget, no window.
"""

import contextlib
import types

import wx

from ui.listbox_list_ctrl import CHECK_MARK, ListBoxListCtrl


class _Stub:
    """A native list reduced to its strings and one selection."""

    def __init__(self):
        self.strings, self._rows, self.writes = [], [], []
        self._checkboxes = False
        self._lc_style = wx.LC_SINGLE_SEL
        self._last_sel = self.selection = wx.NOT_FOUND
        for name in ("InsertItem", "SetItem", "DeleteItem", "_label", "_render", "Append",
                     "_native_selection"):
            setattr(self, name, types.MethodType(getattr(ListBoxListCtrl, name), self))

    def _filter_label(self, text):
        return text

    def _native_write(self, kind, row):
        self.writes.append((kind, row))
        return contextlib.nullcontext()

    def _note_native_write(self):
        pass

    def GetString(self, row):
        return self.strings[row]

    def SetString(self, row, text):
        self.strings[row] = text

    def Insert(self, text, row):
        self.strings.insert(row, text)

    def Delete(self, row):
        del self.strings[row]

    def _selected_rows(self):
        return ListBoxListCtrl._selected_rows(self)

    def GetSelection(self):
        assert self._lc_style & wx.LC_SINGLE_SEL, "wxGTK asserts here"
        return self.selection

    def GetSelections(self):
        return [] if self.selection == wx.NOT_FOUND else [self.selection]

    def SetSelection(self, row):
        self.selection = row

    def HasFocus(self):
        return False


def test_a_row_reads_every_column_with_text():
    ctrl = _Stub()
    ctrl.Append(["Ana", "", "10:00"])
    assert ctrl.strings == ["Ana, 10:00"]
    assert ctrl.writes[0] == ("insert", 0)


def test_a_checked_row_starts_with_the_mark():
    ctrl = _Stub()
    ctrl.Append(["Ana"])
    ctrl._checkboxes, ctrl._rows[0][2] = True, True
    ctrl._render(0)
    assert ctrl.strings == [CHECK_MARK + "Ana"]


def test_inserting_and_deleting_above_keeps_the_selected_row():
    ctrl = _Stub()
    ctrl.Append(["Bia"])
    ctrl.selection = 0
    ctrl.InsertItem(0, "Ana")
    assert ctrl.strings[ctrl.selection] == "Bia"
    ctrl.DeleteItem(0)
    assert ctrl.strings[ctrl.selection] == "Bia"


def test_a_multiple_selection_list_fills_and_empties():
    ctrl = _Stub()
    ctrl._lc_style = wx.LC_REPORT
    ctrl.Append(["Bia"])
    ctrl.selection = 0
    ctrl.InsertItem(0, "Ana")
    ctrl.DeleteItem(0)
    assert ctrl.strings == ["Bia"] and ctrl.selection == 0
