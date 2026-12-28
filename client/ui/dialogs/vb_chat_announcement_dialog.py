"""Settings > Accessibility > "Virtual buffer chat announcements...": whether the
Previous / Next chat keys read a chat like the conversation list or a custom summary, and
which parts that summary holds in which order (core/vb_chat_announcement.py).

Like the copy format window, the parts are a wx.ListCtrl with checkboxes
(NVDA does not expose a wx.CheckListBox's state reliably). Space and Enter
toggle the focused part, Alt+Shift+Up/Down or the Move buttons move it. The
chat name is always read: it cannot be unchecked, only moved. OK saves at once.
"""
import wx

from core.vb_chat_announcement import (
    CUSTOM, FIELDS_SETTING, LIST, MODE_SETTING, NAME, announcement_mode,
    dialog_rows, fields_from_dialog, fields_from_settings)
from ui.dialogs.checked_order_list import CheckedOrderListMixin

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


class VbChatAnnouncementDialog(CheckedOrderListMixin, wx.Dialog):
    ALWAYS_CHECKED = frozenset((NAME,))  # the chat name is always read

    def __init__(self, parent, main_window):
        self._mw = main_window
        i18n = main_window.i18n
        super().__init__(parent, title=i18n.t("vb_chat_announcement_title"),
                         style=wx.DEFAULT_DIALOG_STYLE)
        settings = main_window.settings
        self._order, self._checked = dialog_rows(fields_from_settings(settings))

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
        sizer.Add(self._make_checked_list(label), 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)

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
