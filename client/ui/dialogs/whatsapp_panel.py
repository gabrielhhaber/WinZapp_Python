"""What the "WhatsApp settings" panels of Settings share."""

import wx


class WhatsAppPanelMixin:
    """A panel whose choices live on WhatsApp and are sent by its own button.
    The panel sets ``main_window`` and ``_i18n`` before using it."""

    def _keep_changes_here(self):
        # These panels sit on Settings pages now, and what they hold is sent to
        # WhatsApp by their own button, not by Settings' Apply: edits and loads
        # here must not reach the dialog's change tracking.
        for event in (wx.EVT_TEXT, wx.EVT_CHOICE, wx.EVT_CHECKBOX, wx.EVT_COMBOBOX):
            self.Bind(event, self._keep_event_here)

    def _keep_event_here(self, event):
        """Swallow the change events of this panel's controls (no Skip): the panel sits on a Settings page, and its own button sends to WhatsApp."""

    def _say(self, text):
        self.main_window.speak_output.output(text)

    def _error_box(self, text):
        wx.MessageBox(
            text,
            self._i18n.t("error").format(app_name=self.main_window.app_name),
            wx.OK | wx.ICON_ERROR, self,
        )
