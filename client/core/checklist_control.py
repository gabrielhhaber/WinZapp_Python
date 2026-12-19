"""A checklist of one homogeneous multi-select set ("Ask before:",
"Announce:"): a report-view wx.ListCtrl with real check boxes, which NVDA
reads with the checked state, unlike wx.CheckListBox on wxMSW. Space and
Enter toggle the row; a report-view wx.ListCtrl already jumps to a row on
multi-letter typing (core/combo_search.py), so nothing is bound for that.

The state lives in plain functions so it is tested without a window."""

import wx


def toggle_flags(flags, index):
    """`flags` with row `index` flipped; out-of-range leaves it unchanged."""
    out = list(flags)
    if 0 <= index < len(out):
        out[index] = not out[index]
    return out


def checked_keys(keys, flags):
    """The keys whose row is checked, in order."""
    return [k for k, on in zip(keys, flags) if on]


def row_to_focus_on_enter(selected, count):
    """The row a list takes the focus on when nothing is selected yet: the
    first one, as the other check lists of the program do (reactions, polls);
    None when a row is already current or the list is empty."""
    return 0 if selected < 0 and count > 0 else None


def is_toggle_key(key_code):
    return key_code in (wx.WXK_SPACE, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)


class ChecklistCtrl(wx.ListCtrl):
    """Rows are (key, label); `get_checked()` returns the checked keys."""

    def __init__(self, parent, rows=(), **kwargs):
        kwargs.setdefault("style", wx.LC_REPORT | wx.LC_NO_HEADER | wx.LC_SINGLE_SEL)
        super().__init__(parent, **kwargs)
        self.EnableCheckBoxes(True)
        self.InsertColumn(0, "")
        self._keys = []
        self._labels = []
        self._changed = None
        self._loading = False
        for key, label in rows:
            self.add_row(key, label)
        self.Bind(wx.EVT_SET_FOCUS, self._on_set_focus)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.Bind(wx.EVT_LIST_ITEM_CHECKED, self._on_item_toggled)
        self.Bind(wx.EVT_LIST_ITEM_UNCHECKED, self._on_item_toggled)

    def on_changed(self, callback):
        """`callback()` after the person toggles a row."""
        self._changed = callback

    def _notify_changed(self):
        if self._changed is not None:
            self._changed()

    def add_row(self, key, label, checked=False):
        index = self.GetItemCount()
        self.InsertItem(index, label)
        if checked:
            self.set_row_checked(index, True)
        self._keys.append(key)
        self._labels.append(label)
        self.SetColumnWidth(0, wx.LIST_AUTOSIZE)

    def set_rows(self, rows, *, autosize: bool = False):
        """Replace all rows in one frozen batch without per-row GDI autosize."""
        self._loading = True
        self.Freeze()
        try:
            self.DeleteAllItems()
            self._keys = []
            self._labels = []
            for key, label, checked in rows:
                index = len(self._keys)
                self.InsertItem(index, label)
                if checked:
                    self.CheckItem(index, True)
                self._keys.append(key)
                self._labels.append(label)
            if autosize:
                self.SetColumnWidth(0, wx.LIST_AUTOSIZE)
            else:
                width = max(self.GetClientSize().width - 24, 480)
                self.SetColumnWidth(0, width)
        finally:
            self.Thaw()
            self._loading = False

    def set_checked(self, keys):
        wanted = set(keys)
        freeze = len(self._keys) > 20
        self._loading = True    # a load is not a change the person made
        if freeze:
            self.Freeze()
        try:
            for i, key in enumerate(self._keys):
                desired = key in wanted
                if bool(self.IsItemChecked(i)) != desired:
                    self.CheckItem(i, desired)
        finally:
            if freeze:
                self.Thaw()
            self._loading = False

    def clear(self):
        """Remove every row (a reload, not a change the person made)."""
        self._loading = True
        try:
            self.DeleteAllItems()
        finally:
            self._loading = False
        self._keys = []
        self._labels = []

    def is_row_checked(self, index):
        return self.IsItemChecked(index)

    def set_row_checked(self, index, checked):
        """Check or uncheck one row without telling `on_changed`."""
        self._loading = True
        try:
            self.CheckItem(index, checked)
        finally:
            self._loading = False

    def select_row(self, index):
        """Put the item cursor (and the selection) on row `index`."""
        if 0 <= index < self.GetItemCount():
            self.Select(index)
            self.Focus(index)

    def get_checked(self):
        return checked_keys(
            self._keys, [self.IsItemChecked(i) for i in range(len(self._keys))])

    def _on_set_focus(self, event):
        row = row_to_focus_on_enter(self.GetFirstSelected(), self.GetItemCount())
        if row is not None:
            self.Select(row)
            self.Focus(row)
        event.Skip()

    def _on_item_toggled(self, event):
        # Keyboard, mouse and CheckItem all end here.
        if not self._loading:
            self._notify_changed()
        event.Skip()

    def _on_key_down(self, event):
        if is_toggle_key(event.GetKeyCode()):
            index = self.GetFirstSelected()
            if index != wx.NOT_FOUND:
                self.CheckItem(index, not self.IsItemChecked(index))
            return  # Enter must not reach the dialog's OK button
        event.Skip()

    @property
    def labels(self):
        return list(self._labels)

    def set_label(self, index, label):
        self._labels[index] = label
        self.SetItemText(index, label)
        self.SetColumnWidth(0, wx.LIST_AUTOSIZE)
