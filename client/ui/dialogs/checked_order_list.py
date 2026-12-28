"""A list whose rows are ticked and put in order, for windows that choose which
parts of a line are used and in which order.

It is a wx.ListCtrl with checkboxes (not wx.CheckListBox, whose checked state
NVDA does not expose reliably). Space and Enter toggle the focused row,
Alt+Shift+Up/Down moves it.
"""

import wx

from core.message_copy_format import move_field


class CheckedOrderListMixin:
    """For a dialog that keeps ``_mw``, ``_order`` (names, in order),
    ``_checked`` (the set ticked) and a ``_label(name)``."""

    #: Names that are always used: they can be moved, never unticked.
    ALWAYS_CHECKED = frozenset()
    #: Whether Space held with Ctrl, Shift or Alt toggles too. Where it does
    #: not, that key goes on to the control.
    SPACE_WITH_MODIFIERS = False

    def _make_checked_list(self, label: str) -> wx.ListCtrl:
        self._rendering = False
        self._list = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        self._list.InsertColumn(0, label.replace("&", ""), width=300)
        self._list.EnableCheckBoxes(True)
        self._list.Bind(wx.EVT_LIST_ITEM_CHECKED, self._on_checked)
        self._list.Bind(wx.EVT_LIST_ITEM_UNCHECKED, self._on_checked)
        self._list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
        self._list.Bind(wx.EVT_LIST_ITEM_ACTIVATED,
                        lambda event: self._toggle(event.GetIndex()))
        return self._list

    def _render(self, focus: int):
        self._rendering = True  # CheckItem fires EVT_LIST_ITEM_CHECKED
        self._list.Freeze()
        try:
            self._list.DeleteAllItems()
            for index, name in enumerate(self._order):
                self._list.InsertItem(index, self._label(name))
                if name in self._checked:
                    self._list.CheckItem(index, True)
        finally:
            self._list.Thaw()
            self._rendering = False
        self._list.Focus(focus)
        self._list.Select(focus)

    def _toggle(self, index: int):
        if 0 <= index < len(self._order) and self._order[index] not in self.ALWAYS_CHECKED:
            self._list.CheckItem(index, not self._list.IsItemChecked(index))

    def _on_checked(self, event):
        if self._rendering:
            return
        index = event.GetIndex()
        if not 0 <= index < len(self._order):
            return
        name = self._order[index]
        if name in self.ALWAYS_CHECKED:
            if not self._list.IsItemChecked(index):
                # A click on the box: this part is always used.
                self._rendering = True
                self._list.CheckItem(index, True)
                self._rendering = False
            return
        if self._list.IsItemChecked(index):
            self._checked.add(name)
        else:
            self._checked.discard(name)

    def _on_list_key(self, event):
        key = event.GetKeyCode()
        if key == wx.WXK_SPACE and (self.SPACE_WITH_MODIFIERS or not event.HasAnyModifiers()):
            self._toggle(self._list.GetFocusedItem())
            return
        if (event.AltDown() and event.ShiftDown() and not event.ControlDown()
                and key in (wx.WXK_UP, wx.WXK_DOWN)):
            self._move(-1 if key == wx.WXK_UP else 1)
            return
        event.Skip()

    def _move(self, step: int):
        index = self._list.GetFocusedItem()
        target = move_field(self._order, index, step)
        if target == index:
            return
        self._render(target)
        self._list.SetFocus()
        self._mw.output(self._label(self._order[target]), interrupt=True)
