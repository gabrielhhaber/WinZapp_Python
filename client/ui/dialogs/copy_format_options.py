"""Settings > Messages: the copy format (core/message_copy_format.py) — which
fields a copied line holds and in what order, and whether to ask first."""

import wx


class CopyFormatOptionsMixin:
    def _build_copy_format_options(self, parent, sizer):
        i18n = self.main_window.i18n
        self._copy_format_ask_cb = wx.CheckBox(
            parent, label=i18n.t("ui_copy_format_ask_label"))
        sizer.Add(self._copy_format_ask_cb, 0, wx.ALL, 8)
        self._copy_format_btn = wx.Button(
            parent, label=i18n.t("ui_copy_format_button"))
        self._copy_format_btn.Bind(wx.EVT_BUTTON, self._on_copy_format_button)
        sizer.Add(self._copy_format_btn, 0, wx.LEFT | wx.BOTTOM | wx.RIGHT, 8)

    def _on_copy_format_button(self, event):
        from core.message_copy_format import (
            COPY_FIELDS_SETTING, copy_fields_from_settings)
        from ui.dialogs.copy_format_dialog import CopyFormatDialog
        dialog = CopyFormatDialog(
            self, self.main_window,
            copy_fields_from_settings(self.main_window.settings))
        try:
            if dialog.ShowModal() == wx.ID_OK:
                self.main_window.settings.setdefault(
                    "user_interface", {})[COPY_FIELDS_SETTING] = dialog.fields()
        finally:
            dialog.Destroy()

    # The key is written out so tests/test_settings_dialog_wiring.py's parse
    # can follow it.

    def _load_copy_format_options(self):
        ui = self.main_window.settings.get("user_interface", {})
        self._copy_format_ask_cb.SetValue(bool(ui.get("copy_format_ask", False)))

    def _save_copy_format_options(self):
        self.main_window.settings.setdefault("user_interface", {})[
            "copy_format_ask"] = self._copy_format_ask_cb.GetValue()

    def _relabel_copy_format_options(self):
        i18n = self.main_window.i18n
        self._copy_format_ask_cb.SetLabel(i18n.t("ui_copy_format_ask_label"))
        self._copy_format_btn.SetLabel(i18n.t("ui_copy_format_button"))
