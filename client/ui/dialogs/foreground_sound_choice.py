"""The two "sound while WinZapp is in front" combo boxes of Settings > Sounds.

One for the conversation that is open, one for every other conversation. Each
chooses between the dedicated foreground sound and the background notification
sound. The dialog's EVT_COMBOBOX handler already marks the page dirty.
"""
import wx

from core.foreground_sound import (
    CHOICE_DEDICATED, CHOICES as _CHOICES, SCOPES, foreground_sound_label_key,
)
from core.type_ahead_controls import TypeAheadComboBox


class ForegroundSoundChoice:
    def __init__(self, dialog, page, sizer, *, virtual_buffer: bool = False):
        self._i18n = dialog.main_window.i18n
        self._virtual_buffer = bool(virtual_buffer)
        self._labels = {}
        self._combos = {}
        for scope in SCOPES:
            label = wx.StaticText(
                page,
                label=self._i18n.t(
                    foreground_sound_label_key(scope, self._virtual_buffer)
                ),
            )
            combo = TypeAheadComboBox(page, style=wx.CB_READONLY, choices=self._choice_labels())
            sizer.Add(label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
            sizer.Add(combo, 0, wx.EXPAND | wx.ALL, 8)
            self._labels[scope] = label
            self._combos[scope] = combo

    def _choice_labels(self):
        return [self._i18n.t("foreground_sound_dedicated"),
                self._i18n.t("foreground_sound_notification")]

    def set_virtual_buffer(self, enabled: bool) -> None:
        self._virtual_buffer = bool(enabled)
        for scope in SCOPES:
            self._labels[scope].SetLabel(
                self._i18n.t(foreground_sound_label_key(scope, self._virtual_buffer))
            )

    def select(self, scope: str, choice: str):
        """Show *choice* for *scope*; an unknown value shows the dedicated sound."""
        self._combos[scope].SetSelection(
            _CHOICES.index(choice) if choice in _CHOICES else 0)

    def choice(self, scope: str) -> str:
        index = self._combos[scope].GetSelection()
        return _CHOICES[index] if 0 <= index < len(_CHOICES) else CHOICE_DEDICATED

    def relabel(self, virtual_buffer: bool | None = None):
        self.set_virtual_buffer(
            self._virtual_buffer if virtual_buffer is None else virtual_buffer
        )
        for scope in SCOPES:
            combo = self._combos[scope]
            selection = combo.GetSelection()
            combo.Set(self._choice_labels())
            combo.SetSelection(selection if selection != wx.NOT_FOUND else 0)
