"""Settings > Interface: where focus lands when the global shortcut restores
the program from the tray (core/tray_restore_focus.py)."""

import wx

from core import tray_restore_focus
from core.type_ahead_controls import TypeAheadChoice

_LABEL_KEYS = {
    tray_restore_focus.LAST_FOCUSED: "ui_tray_restore_focus_last",
    tray_restore_focus.CHAT_LIST: "ui_tray_restore_focus_list",
}


def tray_restore_focus_labels(i18n):
    """The drop-down's rows, in tray_restore_focus.MODES order."""
    return [i18n.t(_LABEL_KEYS[mode]) for mode in tray_restore_focus.MODES]


class TrayRestoreFocusOptionsMixin:
    def _build_tray_restore_focus_options(self, parent, sizer):
        i18n = self.main_window.i18n
        self._tray_restore_focus_label = wx.StaticText(
            parent, label=i18n.t("ui_tray_restore_focus_label"))
        sizer.Add(self._tray_restore_focus_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._tray_restore_focus_choice = TypeAheadChoice(
            parent, choices=tray_restore_focus_labels(i18n))
        sizer.Add(self._tray_restore_focus_choice, 0, wx.ALL, 8)

    # The key is written out (not tray_restore_focus.SETTING) so
    # tests/test_settings_dialog_wiring.py's parse can follow it.

    def _load_tray_restore_focus_options(self):
        ui = self.main_window.settings.get("user_interface", {})
        mode = tray_restore_focus.normalize(ui.get("tray_restore_focus"))
        self._tray_restore_focus_choice.SetSelection(tray_restore_focus.MODES.index(mode))

    def _save_tray_restore_focus_options(self):
        index = self._tray_restore_focus_choice.GetSelection()
        modes = tray_restore_focus.MODES
        mode = modes[index] if 0 <= index < len(modes) else tray_restore_focus.DEFAULT
        self.main_window.settings.setdefault("user_interface", {})["tray_restore_focus"] = mode

    def _relabel_tray_restore_focus_options(self):
        i18n = self.main_window.i18n
        self._tray_restore_focus_label.SetLabel(i18n.t("ui_tray_restore_focus_label"))
        selected = self._tray_restore_focus_choice.GetSelection()
        for index, text in enumerate(tray_restore_focus_labels(i18n)):
            self._tray_restore_focus_choice.SetString(index, text)
        self._tray_restore_focus_choice.SetSelection(selected)
