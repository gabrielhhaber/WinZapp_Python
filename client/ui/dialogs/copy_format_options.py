"""Settings > Interface: the button that opens the copy format window
(ui/dialogs/copy_format_dialog.py) — which fields a copied line holds, in what
order, and whether to ask before copying."""

import wx
from core.message_copy_format import copy_asks_first, copy_fields_from_settings
from ui.optional_button import OptionalButton


class CopyFormatOptionsMixin:
    def _build_copy_format_options(self, parent, sizer):
        self._copy_format_btn = OptionalButton(
            parent, self.main_window, "settings", "ui_copy_format_button",
            label=self.main_window.i18n.t("ui_copy_format_button"))
        self._copy_format_btn.Bind(wx.EVT_BUTTON, self._on_copy_format_button)
        sizer.Add(self._copy_format_btn, 0, wx.ALL, 8)
        self._copy_format_fields = copy_fields_from_settings(self.main_window.settings)
        self._copy_format_ask = copy_asks_first(self.main_window.settings)
        self._copy_format_changed = False

    # The choice is a draft like every other option of this window: the
    # button's window changes it here, Settings' OK or Apply saves it, Cancel
    # drops it. (Opened from a mass copy it still saves at once.) The keys are
    # written out so tests/test_settings_dialog_wiring.py's parse can follow them.

    def _load_copy_format_options(self):
        ui = self.main_window.settings.get("user_interface", {})
        self._copy_format_fields = copy_fields_from_settings(self.main_window.settings)
        self._copy_format_ask = bool(ui.get("copy_format_ask", False))
        self._copy_format_changed = False

    def _save_copy_format_options(self):
        if not self._copy_format_changed:
            return
        ui = self.main_window.settings.setdefault("user_interface", {})
        ui["copy_format_fields"] = list(self._copy_format_fields)
        ui["copy_format_ask"] = bool(self._copy_format_ask)
        self._copy_format_changed = False

    def _on_copy_format_button(self, event):
        from ui.dialogs.copy_format_dialog import choose_copy_format
        chosen = choose_copy_format(
            self, self.main_window, self._copy_format_fields, self._copy_format_ask)
        if chosen is None:
            return
        fields, ask = chosen
        if fields != self._copy_format_fields or ask != self._copy_format_ask:
            self._copy_format_fields, self._copy_format_ask = fields, ask
            self._copy_format_changed = True
            self._mark_dirty()

    def _relabel_copy_format_options(self):
        self._copy_format_btn.SetLabel(
            self.main_window.i18n.t("ui_copy_format_button"))
