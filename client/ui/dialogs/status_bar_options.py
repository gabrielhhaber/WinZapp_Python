"""Settings > Interface > Status bar (issue #1162).

One "Status bar..." button on the Interface page opens a window with the
"Show the status bar" box and the list of items: one row per item, a check
box on each, Alt+Shift+Up / Alt+Shift+Down (or the buttons) to move the
selected one, and a button that restores the default configuration. The rules (items, order, defaults) live in ``core/status_bar``.
"""
import wx
from ui.optional_button import OptionalButton

from core import status_bar as sb
from ui.reorder_keys import reorder_direction
from core.checklist_control import ChecklistCtrl
from core.list_order import moved


def item_labels(i18n, items):
    """The list's rows, one label per item of *items*."""
    return [i18n.t(sb.label_key(entry["id"])).replace("&", "") for entry in items]


def alt_shift_direction(event):
    """-1 / 1 for Alt+Shift+Up / Alt+Shift+Down, 0 for any other key."""
    if event.AltDown() and event.ShiftDown() and not event.ControlDown():
        if event.GetKeyCode() == wx.WXK_UP:
            return -1
        if event.GetKeyCode() == wx.WXK_DOWN:
            return 1
    return 0


class StatusBarDialog(wx.Dialog):
    def __init__(self, parent, i18n, enabled, items):
        super().__init__(parent, title=i18n.t("status_bar_dialog_title").replace("&", ""))
        self._i18n = i18n
        self._items = [dict(entry) for entry in sb.normalize_items(items)]

        root = wx.BoxSizer(wx.VERTICAL)
        self._enabled = wx.CheckBox(self, label=i18n.t("status_bar_enable_label"))
        self._enabled.SetValue(bool(enabled))
        root.Add(self._enabled, 0, wx.ALL, 8)
        label = wx.StaticText(self, label=i18n.t("status_bar_list_label"))
        root.Add(label, 0, wx.LEFT | wx.RIGHT, 8)
        # A ListCtrl with check boxes, not a wx.CheckListBox: NVDA reads the
        # checked state of the former and says nothing for the latter (#1251).
        self._list = ChecklistCtrl(
            self, name=i18n.t("status_bar_list_label").replace("&", ""))
        root.Add(self._list, 1, wx.EXPAND | wx.ALL, 8)
        self._fill_rows()
        self._list.select_row(0)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self._up = wx.Button(self, label=i18n.t("status_bar_move_up"))
        self._down = wx.Button(self, label=i18n.t("status_bar_move_down"))
        self._restore = wx.Button(self, label=i18n.t("status_bar_restore_defaults"))
        buttons.Add(self._up, 0, wx.RIGHT, 8)
        buttons.Add(self._down, 0, wx.RIGHT, 8)
        buttons.Add(self._restore, 0)
        root.Add(buttons, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        ok = wx.Button(self, wx.ID_OK, label=i18n.t("ok"))
        cancel = wx.Button(self, wx.ID_CANCEL, label=i18n.t("cancel"))
        ok.SetDefault()
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(ok, 0, wx.RIGHT, 8)
        row.Add(cancel, 0)
        root.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 8)
        self.SetSizerAndFit(root)
        self.SetAffirmativeId(wx.ID_OK)
        self.SetEscapeId(wx.ID_CANCEL)

        self._up.Bind(wx.EVT_BUTTON, lambda e: self._move(-1))
        self._down.Bind(wx.EVT_BUTTON, lambda e: self._move(1))
        self._restore.Bind(wx.EVT_BUTTON, self._on_restore)
        self._list.on_changed(self._on_check)
        self._list.Bind(wx.EVT_KEY_DOWN, self._on_key)
        self._list.SetFocus()

    @property
    def enabled(self):
        return bool(self._enabled.GetValue())

    @property
    def items(self):
        return [dict(entry) for entry in self._items]

    def _fill_rows(self):
        labels = item_labels(self._i18n, self._items)
        for entry, label in zip(self._items, labels):
            self._list.add_row(entry["id"], label, bool(entry["on"]))

    def _reload(self, selected):
        self._list.Freeze()
        self._list.clear()
        self._fill_rows()
        self._list.select_row(selected)
        self._list.Thaw()
        self._list.SetFocus()

    def _on_check(self):
        for index, entry in enumerate(self._items):
            entry["on"] = self._list.is_row_checked(index)

    def _move(self, step):
        index = self._list.GetFirstSelected()
        if index == wx.NOT_FOUND:
            return
        self._items, target = moved(self._items, index, step)
        self._reload(target)

    def _on_restore(self, event):
        self._items = sb.default_items()
        self._reload(0)

    def _on_key(self, event):
        direction = alt_shift_direction(event) or reorder_direction(self, event)
        if direction:
            self._move(direction)
            return
        event.Skip()


class StatusBarOptionsMixin:
    def _build_status_bar_options(self, parent, sizer):
        i18n = self.main_window.i18n
        self._status_bar_enabled = True
        self._status_bar_items = sb.default_items()
        self._status_bar_changed = False
        self._status_bar_btn = OptionalButton(
            parent, self.main_window, "settings", "status_bar_button",
            label=i18n.t("status_bar_button"))
        sizer.Add(self._status_bar_btn, 0, wx.ALL, 8)
        self._status_bar_btn.Bind(wx.EVT_BUTTON, self._on_status_bar_button)

    # The keys are written out (not sb.SECTION) so
    # tests/test_settings_dialog_wiring.py's parse can follow them.

    def _load_status_bar_options(self):
        saved = self.main_window.settings.get("status_bar", {})
        self._status_bar_enabled = sb.is_enabled(self.main_window.settings)
        self._status_bar_items = sb.normalize_items(saved.get("items"))
        self._status_bar_changed = False

    def _save_status_bar_options(self):
        section = self.main_window.settings.setdefault("status_bar", {})
        section["enabled"] = bool(self._status_bar_enabled)
        if self._status_bar_changed:
            section["items"] = [dict(entry) for entry in self._status_bar_items]
            self._status_bar_changed = False

    def _relabel_status_bar_options(self):
        self._status_bar_btn.SetLabel(self.main_window.i18n.t("status_bar_button"))

    def _apply_status_bar_live(self):
        apply = getattr(self.main_window, "apply_status_bar_settings", None)
        if callable(apply):
            apply()

    def _on_status_bar_button(self, event):
        dialog = StatusBarDialog(
            self, self.main_window.i18n, self._status_bar_enabled, self._status_bar_items)
        try:
            if dialog.ShowModal() != wx.ID_OK:
                return
            if dialog.enabled != self._status_bar_enabled:
                self._status_bar_enabled = dialog.enabled
                self._status_bar_changed = True
            if dialog.items != self._status_bar_items:
                self._status_bar_items = dialog.items
                self._status_bar_changed = True
            if self._status_bar_changed:
                self._mark_dirty()
        finally:
            dialog.Destroy()
