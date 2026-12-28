"""Which fields a copied message line holds, and in what order.

Opened before a mass copy when its "ask before copying" box is on, and from
the "Copy format..." button of Settings > Interface. The box is in this window
(not on the settings page) so the choice can be turned off where it is asked.

The fields are a wx.ListCtrl with checkboxes (not wx.CheckListBox, whose checked state NVDA does not expose
reliably); Space and Enter toggle the focused row, Alt+Shift+Up/Down moves it.
"""

import wx

from core.message_copy_format import (
    COPY_ASK_SETTING, COPY_FIELDS_SETTING, copy_asks_first, dialog_rows,
    fields_from_dialog)
from ui.dialogs.checked_order_list import CheckedOrderListMixin

_LABELS = {
    "datetime": "copy_format_field_datetime",
    "sender": "copy_format_field_sender",
    "text": "copy_format_field_text",
}


class CopyFormatDialog(CheckedOrderListMixin, wx.Dialog):
    """After ShowModal() == wx.ID_OK, ``fields()`` is the chosen list."""

    SPACE_WITH_MODIFIERS = True

    def __init__(self, parent, main_window, current, ask=None):
        self._mw = main_window
        i18n = main_window.i18n
        super().__init__(parent, title=i18n.t("copy_format_title"),
                         style=wx.DEFAULT_DIALOG_STYLE)
        self._order, self._checked = dialog_rows(current)

        sizer = wx.BoxSizer(wx.VERTICAL)
        label = i18n.t("copy_format_list_label")
        sizer.Add(wx.StaticText(self, label=label), 0,
                  wx.LEFT | wx.TOP | wx.RIGHT, 8)
        sizer.Add(self._make_checked_list(label), 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        sizer.Add(wx.StaticText(self, label=i18n.t("copy_format_hint")), 0,
                  wx.ALL, 8)
        self._ask = wx.CheckBox(self, label=i18n.t("ui_copy_format_ask_label"))
        self._ask.SetValue(copy_asks_first(main_window.settings) if ask is None else bool(ask))
        sizer.Add(self._ask, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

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
        self._list.SetFocus()

    def ask_first(self) -> bool:
        return self._ask.GetValue()

    def fields(self) -> list:
        return fields_from_dialog(self._order, self._checked)

    def _label(self, name: str) -> str:
        return self._mw.i18n.t(_LABELS[name])

def choose_copy_format(parent, main_window, fields, ask) -> "tuple[list, bool] | None":
    """Show the dialog over `fields` and `ask`; (fields, ask) on OK, else None.
    Stores nothing: Settings keeps the pair as a draft until its own OK."""
    dialog = CopyFormatDialog(parent, main_window, fields, ask)
    try:
        if dialog.ShowModal() != wx.ID_OK:
            return None
        return dialog.fields(), dialog.ask_first()
    finally:
        dialog.Destroy()


def edit_copy_format(parent, main_window) -> "list | None":
    """Show the dialog over the saved choice; on OK store the fields and the
    "ask first" box and return the fields, else None. For the copy that asks
    first; Settings > Interface stages its choice instead."""
    from core.message_copy_format import copy_fields_from_settings
    chosen = choose_copy_format(
        parent, main_window, copy_fields_from_settings(main_window.settings),
        copy_asks_first(main_window.settings))
    if chosen is None:
        return None
    fields, ask = chosen
    ui = main_window.settings.setdefault("user_interface", {})
    ui[COPY_FIELDS_SETTING] = fields
    ui[COPY_ASK_SETTING] = ask
    main_window.save_settings()
    return fields
