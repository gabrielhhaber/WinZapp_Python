"""Settings > Interface: the button that opens the copy format window
(ui/dialogs/copy_format_dialog.py) — which fields a copied line holds, in what
order, and whether to ask before copying."""

import wx
from ui.optional_button import OptionalButton


class CopyFormatOptionsMixin:
    def _build_copy_format_options(self, parent, sizer):
        self._copy_format_btn = OptionalButton(
            parent, self.main_window, "settings", "ui_copy_format_button",
            label=self.main_window.i18n.t("ui_copy_format_button"))
        self._copy_format_btn.Bind(wx.EVT_BUTTON, self._on_copy_format_button)
        sizer.Add(self._copy_format_btn, 0, wx.ALL, 8)

    def _on_copy_format_button(self, event):
        from ui.dialogs.copy_format_dialog import edit_copy_format
        edit_copy_format(self, self.main_window)

    def _relabel_copy_format_options(self):
        self._copy_format_btn.SetLabel(
            self.main_window.i18n.t("ui_copy_format_button"))
