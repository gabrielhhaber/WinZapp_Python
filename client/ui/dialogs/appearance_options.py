"""Settings > Interface: appearance, follow Windows / light / dark
(core/appearance.py, issue #1063).

A plain label and drop-down on the Interface page. The default is light, which
leaves every control as it always was; Apply paints the open windows at once
(main_window/appearance.py)."""

import wx

from core import appearance
from core.type_ahead_controls import TypeAheadChoice

_LABEL_KEYS = {
    appearance.SYSTEM: "ui_appearance_system",
    appearance.LIGHT: "ui_appearance_light",
    appearance.DARK: "ui_appearance_dark",
}


def appearance_choice_labels(i18n):
    """The drop-down's rows, in appearance.MODES order."""
    return [i18n.t(_LABEL_KEYS[mode]) for mode in appearance.MODES]


class AppearanceOptionsMixin:
    def _build_appearance_options(self, parent, sizer):
        i18n = self.main_window.i18n
        self._appearance_label = wx.StaticText(parent, label=i18n.t("ui_appearance_label"))
        sizer.Add(self._appearance_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._appearance_choice = TypeAheadChoice(parent, choices=appearance_choice_labels(i18n))
        sizer.Add(self._appearance_choice, 0, wx.ALL, 8)

    # The key is written out (not appearance.SETTING) so
    # tests/test_settings_dialog_wiring.py's parse can follow it.

    def _load_appearance_options(self):
        ui = self.main_window.settings.get("user_interface", {})
        mode = appearance.normalize(ui.get("appearance", "light"))
        self._appearance_choice.SetSelection(appearance.MODES.index(mode))

    def _save_appearance_options(self):
        index = self._appearance_choice.GetSelection()
        modes = appearance.MODES
        mode = modes[index] if 0 <= index < len(modes) else appearance.DEFAULT
        self.main_window.settings.setdefault("user_interface", {})["appearance"] = mode

    def _relabel_appearance_options(self):
        i18n = self.main_window.i18n
        self._appearance_label.SetLabel(i18n.t("ui_appearance_label"))
        # SetString re-inserts the row on Windows and can drop the selection.
        selected = self._appearance_choice.GetSelection()
        for index, text in enumerate(appearance_choice_labels(i18n)):
            self._appearance_choice.SetString(index, text)
        self._appearance_choice.SetSelection(selected)

    def _apply_appearance_live(self):
        """The saved appearance on every open window, the Settings window included."""
        apply = getattr(self.main_window, "apply_appearance", None)
        if callable(apply):
            apply()
