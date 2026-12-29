"""VoiceOver-visible stand-in for wx.ListCtrl on macOS.

The list itself is ui/listbox_list_ctrl.py, shared with the Linux layer (on
macOS wx.ListCtrl is completely absent from the accessibility tree, verified
2026-09-28 by walking the AX tree of a test frame). Here are the Mac parts:
VoiceOver's native rows (native_rows.py), its cursor (vo_focus_mac.py) and the
Mac wording of shortcuts.
"""

import wx

from ui.listbox_list_ctrl import CHECK_MARK, ListBoxListCtrl, edge_row, row_height  # noqa: F401

from . import vo_focus_mac


class MacListCtrl(ListBoxListCtrl):
    def _filter_label(self, text):
        from .accessibility_mac import TEXT_FILTERS
        for f in TEXT_FILTERS:   # e.g. "Chats alt+1" built in code -> Mac keys
            text = f(text)
        return text

    def _adopt_native(self):
        from . import native_rows
        native_rows.adopt(self)

    def _native_write(self, kind, row):
        from . import native_rows
        if kind == "row":
            # Only this row's text: native_rows updates it in place instead
            # of wx reloading the whole table under VoiceOver's cursor.
            return native_rows.row_only(self, row)
        return native_rows.change(
            self, native_rows.INSERT if kind == "insert" else native_rows.DELETE, row)

    def _note_native_write(self):
        # Every wx.ListBox write reloads the native table; a chat open waits
        # for those to stop before pointing VoiceOver at the field.
        vo_focus_mac.note_list_write(self)


def install():
    wx.ListCtrl = MacListCtrl
