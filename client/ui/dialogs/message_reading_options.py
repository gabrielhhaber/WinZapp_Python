"""Settings > Accessibility > Spoken content: how a message row is read. The
reading profile (ui/conversation_panel/row_reading.py) — default, content first,
concise — on top of it, the reading order of the five row parts
(ui/conversation_panel/row_order.py), and the extra pauses in a row, each off
until checked (ui/conversation_panel/row_punctuation.py)."""

import wx

from core.checklist_control import ChecklistCtrl
from ui.conversation_panel import row_order as row_order_module
from ui.conversation_panel import row_punctuation, row_reading

_PROFILE_KEYS = ("ui_message_reading_profile_default",
                 "ui_message_reading_profile_content_first",
                 "ui_message_reading_profile_concise")
# In row_punctuation.PAUSE_OPTIONS order.
_PAUSE_KEYS = ("ui_message_row_pause_after_message",
               "ui_message_row_pause_quoted_line",
               "ui_message_row_pause_reactions_line",
               "ui_message_row_pause_reactions_colon")


class MessageReadingOptionsMixin:
    def _build_message_reading_options(self, parent, sizer):
        i18n = self.main_window.i18n
        # Options in row_reading.PROFILES order.
        self._reading_profile_radio = wx.RadioBox(
            parent,
            label=i18n.t("ui_message_reading_profile_label"),
            choices=[i18n.t(key) for key in _PROFILE_KEYS],
            majorDimension=1,
            style=wx.RA_SPECIFY_COLS,
        )
        sizer.Add(self._reading_profile_radio, 0, wx.EXPAND | wx.ALL, 8)

        # Reading order of a message-list row (ui/conversation_panel/row_order.py).
        # The working copy is applied on Save/Apply.
        self._message_row_order = list(row_order_module.NAME_FIRST)
        self._message_row_order_changed = False
        self._message_row_order_btn = wx.Button(
            parent, label=i18n.t("speech_message_row_order_button")
        )
        sizer.Add(self._message_row_order_btn, 0, wx.ALL, 8)
        self._message_row_order_btn.Bind(wx.EVT_BUTTON, self._on_message_row_order)

        self._row_pauses_caption = wx.StaticText(
            parent, label=i18n.t("ui_message_row_pauses_caption"))
        sizer.Add(self._row_pauses_caption, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._row_pauses_list = ChecklistCtrl(
            parent, [(name, i18n.t(key)) for name, key
                     in zip(row_punctuation.PAUSE_OPTIONS, _PAUSE_KEYS)],
            size=(-1, 110))
        self._row_pauses_list.on_changed(self._mark_dirty)
        sizer.Add(self._row_pauses_list, 0, wx.EXPAND | wx.ALL, 8)

    # The key is written out (not row_reading.SETTING) so
    # tests/test_settings_dialog_wiring.py's parse can follow it.

    def _load_message_reading_options(self):
        ui = self.main_window.settings.get("user_interface", {})
        profile = ui.get("message_reading_profile", "default")
        if profile not in row_reading.PROFILES:
            profile = row_reading.DEFAULT
        self._reading_profile_radio.SetSelection(row_reading.PROFILES.index(profile))
        speech = self.main_window.settings.get("speech_content", {})
        saved_order = speech.get("message_row_order")
        self._message_row_order = (
            list(saved_order) if row_order_module.valid_order(saved_order)
            else list(row_order_module.NAME_FIRST)
        )
        self._message_row_order_changed = False
        self._row_pauses_list.set_checked(
            row_punctuation.row_pauses(self.main_window.settings))

    def _save_message_reading_options(self) -> bool:
        """Store the choices; True when the profile, the order or the pauses
        differ from what was saved, so the open conversation's rows are written again."""
        index = self._reading_profile_radio.GetSelection()
        profiles = row_reading.PROFILES
        profile = profiles[index] if 0 <= index < len(profiles) else row_reading.DEFAULT
        ui = self.main_window.settings.setdefault("user_interface", {})
        changed = row_reading.reading_profile(self.main_window.settings) != profile
        ui["message_reading_profile"] = profile
        pauses = self._row_pauses_list.get_checked()
        if row_punctuation.row_pauses(self.main_window.settings) != frozenset(pauses):
            changed = True
        ui["message_row_pauses"] = pauses
        if self._message_row_order_changed:
            self.main_window.settings.setdefault("speech_content", {})[
                "message_row_order"
            ] = list(self._message_row_order)
            self._message_row_order_changed = False
            changed = True
        return changed

    def _relabel_message_reading_options(self):
        i18n = self.main_window.i18n
        self._reading_profile_radio.SetLabel(i18n.t("ui_message_reading_profile_label"))
        for index, key in enumerate(_PROFILE_KEYS):
            self._reading_profile_radio.SetItemLabel(index, i18n.t(key))
        self._message_row_order_btn.SetLabel(i18n.t("speech_message_row_order_button"))
        self._row_pauses_caption.SetLabel(i18n.t("ui_message_row_pauses_caption"))
        for index, key in enumerate(_PAUSE_KEYS):
            self._row_pauses_list.set_label(index, i18n.t(key))

    def _on_message_row_order(self, event):
        from ui.dialogs.message_row_order_dialog import MessageRowOrderDialog
        dialog = MessageRowOrderDialog(
            self, self.main_window.i18n, self._message_row_order,
            row_punctuation.AFTER_MESSAGE in self._row_pauses_list.get_checked())
        try:
            if dialog.ShowModal() == wx.ID_OK and dialog.order != list(self._message_row_order):
                self._message_row_order = dialog.order
                self._message_row_order_changed = True
                self._mark_dirty()
        finally:
            dialog.Destroy()
