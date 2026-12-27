"""Settings > Advanced: for how long a mentioned person WhatsApp has no name
for is not asked about again (core/unnamed_contacts.py). The time is only on
the page while the box is ticked."""

import wx

from core import unnamed_contacts
from ui.dialogs.numeric_fields import make_number_field, read_number

_RANGE = (unnamed_contacts.MIN_MINUTES, unnamed_contacts.MAX_MINUTES)


class UnnamedContactsOptionsMixin:
    def _build_unnamed_contacts_options(self, parent, sizer):
        i18n = self.main_window.i18n
        self._unnamed_cache_check = wx.CheckBox(
            parent, label=i18n.t("advanced_unnamed_cache_check"))
        sizer.Add(self._unnamed_cache_check, 0, wx.ALL, 8)
        self._unnamed_cache_label = wx.StaticText(
            parent, label=i18n.t("advanced_unnamed_cache_minutes_label"))
        sizer.Add(self._unnamed_cache_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._unnamed_cache_spin = make_number_field(
            parent, *_RANGE, initial=unnamed_contacts.DEFAULT_MINUTES,
            on_change=self._mark_dirty)
        sizer.Add(self._unnamed_cache_spin, 0, wx.ALL, 8)
        self._unnamed_cache_check.Bind(
            wx.EVT_CHECKBOX,
            lambda event: (self._show_unnamed_contacts_minutes(), event.Skip()))

    def _show_unnamed_contacts_minutes(self):
        shown = self._unnamed_cache_check.GetValue()
        self._unnamed_cache_label.Show(shown)
        self._unnamed_cache_spin.Show(shown)
        self._advanced_page.Layout()

    def _load_unnamed_contacts_options(self):
        settings = self.main_window.settings
        self._unnamed_cache_check.SetValue(unnamed_contacts.cache_enabled(settings))
        self._unnamed_cache_spin.SetValue(unnamed_contacts.cache_minutes(settings))
        self._show_unnamed_contacts_minutes()

    # The keys are written out (not unnamed_contacts.ENABLED_KEY etc.) so
    # tests/test_settings_dialog_wiring.py's parse can follow them.

    def _save_unnamed_contacts_options(self):
        section = self.main_window.settings.setdefault("advanced", {})
        section["unnamed_contacts_cache_enabled"] = self._unnamed_cache_check.GetValue()
        section["unnamed_contacts_cache_minutes"] = read_number(
            self._unnamed_cache_spin, *_RANGE)

    def _relabel_unnamed_contacts_options(self):
        i18n = self.main_window.i18n
        self._unnamed_cache_check.SetLabel(i18n.t("advanced_unnamed_cache_check"))
        self._unnamed_cache_label.SetLabel(i18n.t("advanced_unnamed_cache_minutes_label"))
