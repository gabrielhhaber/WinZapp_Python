"""Settings > Accessibility > "Virtual buffer chat announcements...": whether the
Previous / Next chat keys read a chat like the conversation list or a custom summary, and
which parts that summary holds in which order (core/vb_chat_announcement.py).

Like the copy format window, the parts are a wx.ListCtrl with checkboxes
(NVDA does not expose a wx.CheckListBox's state reliably). Space and Enter
toggle the focused part, Alt+Shift+Up/Down or the Move buttons move it. The
chat name is always read: it cannot be unchecked, only moved. OK saves at once.
"""
import wx

from core.message_copy_format import move_field
from core.vb_chat_announcement import (
    CUSTOM, FIELDS_SETTING, LIST, MODE_SETTING, NAME, announcement_mode,
    dialog_rows, fields_from_dialog, fields_from_settings)

_MODES = (LIST, CUSTOM)
_MODE_KEYS = ("vb_chat_announcement_mode_list", "vb_chat_announcement_mode_custom")
_LABELS = {
    "name": "vb_chat_field_name",
    "unread": "vb_chat_field_unread",
    "activity": "vb_chat_field_activity",
    "preview": "vb_chat_field_preview",
    "pinned": "vb_chat_field_pinned",
    "muted": "vb_chat_field_muted",
    "archived": "vb_chat_field_archived",
    "blocked": "vb_chat_field_blocked",
    "position": "vb_chat_field_position",
}


class VbChatAnnouncementOptionsMixin:
    def _build_vb_chat_announcement_options(self, parent, sizer):
        self._vb_chat_announcement_btn = wx.Button(
            parent, label=self.main_window.i18n.t("vb_chat_announcement_button"))
        self._vb_chat_announcement_btn.Bind(wx.EVT_BUTTON, self._on_vb_chat_announcement)
        sizer.Add(self._vb_chat_announcement_btn, 0, wx.ALL, 8)

    def _on_vb_chat_announcement(self, event):
        edit_vb_chat_announcement(self, self.main_window)

    def _relabel_vb_chat_announcement_options(self):
        self._vb_chat_announcement_btn.SetLabel(
            self.main_window.i18n.t("vb_chat_announcement_button"))


class VbChatAnnouncementDialog(wx.Dialog):
    def __init__(self, parent, main_window):
        self._mw = main_window
        i18n = main_window.i18n
        super().__init__(parent, title=i18n.t("vb_chat_announcement_title"),
                         style=wx.DEFAULT_DIALOG_STYLE)
        settings = main_window.settings
        self._order, self._checked = dialog_rows(fields_from_settings(settings))
        self._rendering = False

        sizer = wx.BoxSizer(wx.VERTICAL)
        self._mode = wx.RadioBox(
            self, label=i18n.t("vb_chat_announcement_mode_label"),
            choices=[i18n.t(key) for key in _MODE_KEYS],
            majorDimension=1, style=wx.RA_SPECIFY_COLS)
        self._mode.SetSelection(_MODES.index(announcement_mode(settings)))
        self._mode.Bind(wx.EVT_RADIOBOX, lambda e: self._sync_enabled())
        sizer.Add(self._mode, 0, wx.EXPAND | wx.ALL, 8)

        label = i18n.t("vb_chat_announcement_list_label")
        sizer.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT, 8)
        self._list = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        self._list.InsertColumn(0, label.replace("&", ""), width=300)
        self._list.EnableCheckBoxes(True)
        self._list.Bind(wx.EVT_LIST_ITEM_CHECKED, self._on_checked)
        self._list.Bind(wx.EVT_LIST_ITEM_UNCHECKED, self._on_checked)
        self._list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
        self._list.Bind(wx.EVT_LIST_ITEM_ACTIVATED,
                        lambda event: self._toggle(event.GetIndex()))
        sizer.Add(self._list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)

        moves = wx.BoxSizer(wx.HORIZONTAL)
        self._up = wx.Button(self, label=i18n.t("message_row_move_up"))
        self._down = wx.Button(self, label=i18n.t("message_row_move_down"))
        self._restore = wx.Button(self, label=i18n.t("vb_chat_announcement_restore"))
        for button in (self._up, self._down, self._restore):
            moves.Add(button, 0, wx.RIGHT, 8)
        self._up.Bind(wx.EVT_BUTTON, lambda e: self._move(-1))
        self._down.Bind(wx.EVT_BUTTON, lambda e: self._move(1))
        self._restore.Bind(wx.EVT_BUTTON, lambda e: self._restore_defaults())
        sizer.Add(moves, 0, wx.ALL, 8)
        sizer.Add(wx.StaticText(self, label=i18n.t("vb_chat_announcement_hint")),
                  0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        buttons = wx.StdDialogButtonSizer()
        ok = wx.Button(self, wx.ID_OK, i18n.t("ok"))
        ok.SetDefault()
        buttons.AddButton(ok)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL, i18n.t("cancel")))
        buttons.Realize()
        sizer.Add(buttons, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        self.SetSizerAndFit(sizer)
        self.CentreOnParent()
        self._render(0)
        self._sync_enabled()
        self._mode.SetFocus()

    def mode(self) -> str:
        return _MODES[self._mode.GetSelection()]

    def fields(self) -> list:
        return fields_from_dialog(self._order, self._checked)

    def _label(self, name: str) -> str:
        return self._mw.i18n.t(_LABELS[name])

    def _sync_enabled(self):
        custom = self.mode() == CUSTOM
        for control in (self._list, self._up, self._down, self._restore):
            control.Enable(custom)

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
        if 0 <= index < len(self._order) and self._order[index] != NAME:
            self._list.CheckItem(index, not self._list.IsItemChecked(index))

    def _on_checked(self, event):
        if self._rendering:
            return
        index = event.GetIndex()
        if not 0 <= index < len(self._order):
            return
        name = self._order[index]
        if name == NAME:
            if not self._list.IsItemChecked(index):
                # A click on the box: the name is always read.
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
        if key == wx.WXK_SPACE and not event.HasAnyModifiers():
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

    def _restore_defaults(self):
        self._order, self._checked = dialog_rows(None)
        self._render(0)
        self._list.SetFocus()


def edit_vb_chat_announcement(parent, main_window) -> bool:
    """Show the window over the saved choice; on OK store it. True when saved."""
    dialog = VbChatAnnouncementDialog(parent, main_window)
    try:
        if dialog.ShowModal() != wx.ID_OK:
            return False
        accessibility = main_window.settings.setdefault("accessibility", {})
        accessibility[MODE_SETTING] = dialog.mode()
        accessibility[FIELDS_SETTING] = dialog.fields()
        main_window.save_settings()
        return True
    finally:
        dialog.Destroy()
