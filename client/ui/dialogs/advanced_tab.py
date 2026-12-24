"""Settings > Advanced: options most people never need, kept out of their way.

* the log level of log.log (core/log_level.py), applied at once;
* a fixed port for the bundled API, from the next start: the account's own
  Node port with WPPConnect (core/local_api_port.py, per account), the
  bridge's port with Neonize (connection.neonize_port, install-wide: one bridge
  serves every account). One box, two stored values: the box shows the one of
  the engine chosen, and keeps the other aside while the engine is switched
  back and forth;
* showing every WPPConnect Server release, not only the approved ones
  (core/wpp_upstream.py). Install-wide, like the other update switches, so
  SettingsDialog loads and writes it with them (_load_install_wide_values(),
  _apply_install_wide_values()); this page only builds the box;
* how long a mentioned person WhatsApp has no name for is not asked about again
  (unnamed_contacts_options.py), per account;
* exporting the current account's logs, and the Neonize bridge's, to one zip
  for a bug report (core/log_export.py), done at once, saved nowhere else.
"""

import logging
import os
import threading

import wx

from core import connection_engine as engines
from core import local_api_port, log_export, log_level
from core.type_ahead_controls import TypeAheadChoice
from ui.dialogs.unnamed_contacts_options import UnnamedContactsOptionsMixin

#: The label key of each level, in core.log_level.LEVELS order.
LEVEL_LABEL_KEYS = {
    "debug": "advanced_log_level_debug",
    "info": "advanced_log_level_info",
    "warning": "advanced_log_level_warning",
    "error": "advanced_log_level_error",
}


def level_labels(t) -> list:
    """The Choice's items, translated with *t*."""
    return [t(LEVEL_LABEL_KEYS[name]) for name in log_level.LEVELS]


def level_index(settings) -> int:
    """The Choice selection for the configured level."""
    return log_level.LEVELS.index(log_level.level_name(settings))


class AdvancedTabMixin(UnnamedContactsOptionsMixin):
    """The Advanced page of `SettingsDialog`."""

    def _build_advanced_page(self) -> None:
        i18n = self.main_window.i18n
        sizer = wx.BoxSizer(wx.VERTICAL)

        self._log_level_label = wx.StaticText(
            self._advanced_page, label=i18n.t("advanced_log_level_label"))
        sizer.Add(self._log_level_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._log_level_choice = TypeAheadChoice(
            self._advanced_page, choices=level_labels(i18n.t))
        sizer.Add(self._log_level_choice, 0, wx.ALL, 8)

        self._fixed_port_check = wx.CheckBox(
            self._advanced_page, label=i18n.t("advanced_fixed_port_check"))
        sizer.Add(self._fixed_port_check, 0, wx.ALL, 8)
        self._fixed_port_label = wx.StaticText(
            self._advanced_page, label=i18n.t("advanced_fixed_port_label"))
        sizer.Add(self._fixed_port_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._fixed_port_field = wx.TextCtrl(self._advanced_page, style=wx.TE_DONTWRAP)
        sizer.Add(self._fixed_port_field, 0, wx.EXPAND | wx.ALL, 8)
        self._fixed_port_check.Bind(
            wx.EVT_CHECKBOX, lambda event: (self._sync_fixed_port_field(), event.Skip()))
        # Which engine's value the box holds (see _follow_port_slot()).
        self._port_shown = self._port_key()
        self._fixed_port_label.SetLabel(i18n.t(self._fixed_port_label_key()))

        self._wpp_all_updates_check = wx.CheckBox(
            self._advanced_page, label=i18n.t("advanced_wpp_all_updates_check"))
        sizer.Add(self._wpp_all_updates_check, 0, wx.ALL, 8)

        self._build_unnamed_contacts_options(self._advanced_page, sizer)

        self._export_logs_btn = wx.Button(
            self._advanced_page, label=i18n.t("advanced_export_logs_button"))
        self._export_logs_btn.Bind(wx.EVT_BUTTON, self._on_export_logs)
        sizer.Add(self._export_logs_btn, 0, wx.ALL, 8)

        self._import_local_history_btn = wx.Button(
            self._advanced_page, label=i18n.t("advanced_import_local_history_button"))
        self._import_local_history_btn.Bind(wx.EVT_BUTTON, self._on_import_local_history)
        sizer.Add(self._import_local_history_btn, 0, wx.ALL, 8)

        self._advanced_page.SetSizer(sizer)

    def _on_export_logs(self, event=None) -> None:
        """Ask where to save, then zip the logs off the wx thread and say how
        it went (a big log.log takes a few seconds)."""
        from app_paths import log_path
        from core import save_location
        from ui.dialogs.settings_pages import dialog_owner
        i18n = self.main_window.i18n
        sources = log_export.log_sources(log_path(), _bridge_run_folder())
        if not sources:
            self.main_window.speak_output.output(i18n.t("advanced_export_logs_none"))
            return
        settings = self.main_window.settings
        dialog = wx.FileDialog(
            dialog_owner(self), i18n.t("save_as"),
            defaultDir=save_location.resolve_save_dialog_folder(settings),
            defaultFile=log_export.default_name(), wildcard="ZIP (*.zip)|*.zip",
            style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT)
        try:
            if dialog.ShowModal() != wx.ID_OK:
                return
            target = dialog.GetPath()
        finally:
            dialog.Destroy()
        if not target.lower().endswith(".zip"):
            target += ".zip"
        remember = getattr(self.main_window, "remember_save_folder", None)
        if callable(remember):
            remember(target)
        speak = self.main_window.speak_output.output
        speak(i18n.t("advanced_export_logs_working"))

        def work():
            try:
                written, skipped = log_export.write_zip(target, sources)
            except OSError as error:
                logging.warning("[log_export] could not write the zip: %s",
                                type(error).__name__)
                wx.CallAfter(speak, i18n.t("advanced_export_logs_failed"))
                return
            if skipped:
                logging.warning("[log_export] %d log(s) could not be read: %s",
                                len(skipped), ", ".join(os.path.basename(n) for n in skipped))
            wx.CallAfter(speak, i18n.t("advanced_export_logs_done").format(count=written))

        threading.Thread(target=work, daemon=True, name="log-export").start()

    def _custom_api_on(self) -> bool:
        """The custom API switch: the Connection page's box once it is built,
        else what is stored, which that page could not have changed."""
        custom = vars(self).get("_custom_api_check")
        if custom is not None:
            return bool(custom.GetValue())
        read = getattr(self.main_window, "install_wide_values", None)
        stored = read() if callable(read) else {}
        return bool(((stored or {}).get("connection") or {}).get("wpp_custom_api", False))

    def _bridge_engine_on(self) -> bool:
        """The Neonize engine is the one in use (the Connection page's choice
        once it is built, else what is stored): its bridge listens on the fixed
        port too, so the box is not for the custom API alone."""
        shown = vars(self).get("_engine_shown")
        if shown is not None:
            return shown == engines.NEONIZE
        read = getattr(self.main_window, "install_wide_values", None)
        stored = read() if callable(read) else {}
        return engines.engine_from_connection(
            (stored or {}).get("connection") or {}) == engines.NEONIZE

    def _port_key(self) -> str:
        """Whose port the box shows: "neonize" (the bridge's, install-wide) or
        "account" (WPPConnect's Node, this account's own)."""
        return "neonize" if self._bridge_engine_on() else "account"

    def _fixed_port_label_key(self) -> str:
        """The field's caption: with Neonize it says the port is for every
        account, which the box would otherwise not tell."""
        return ("advanced_fixed_port_label_neonize" if self._port_key() == "neonize"
                else "advanced_fixed_port_label")

    def _port_slots(self) -> dict:
        """(ticked, text) of each engine's port while the other is shown."""
        return vars(self).setdefault(
            "_port_slot_values", {"neonize": (False, ""), "account": (False, "")})

    def _port_of(self, key):
        """The usable port of *key* ("neonize" or "account"), or None for
        automatic, whether the box shows it now or it is kept aside."""
        if vars(self).get("_port_shown", self._port_key()) == key:
            ticked, text = self._fixed_port_check.GetValue(), self._fixed_port_field.GetValue()
        else:
            ticked, text = self._port_slots()[key]
        return local_api_port.parse_port(text) if ticked else None

    def _set_port_slot(self, key, port) -> None:
        """Show (or keep aside) *port*, None for automatic, as *key*'s value."""
        ticked, text = port is not None, str(port) if port is not None else ""
        if vars(self).get("_port_shown", self._port_key()) == key:
            self._fixed_port_check.SetValue(ticked)
            self._fixed_port_field.SetValue(text)
        else:
            self._port_slots()[key] = (ticked, text)
        self._sync_fixed_port_field()

    def _neonize_port_value(self) -> int:
        """The bridge's port as the dialog has it now: 0 for the default."""
        return self._port_of("neonize") or 0

    def _follow_port_slot(self) -> None:
        """The engine chosen on the Connection page changed what the box is
        for: put the other port in it, keeping what was typed for the first."""
        key = self._port_key()
        shown = vars(self).get("_port_shown", key)
        if shown != key:
            slots = self._port_slots()
            slots[shown] = (self._fixed_port_check.GetValue(), self._fixed_port_field.GetValue())
            ticked, text = slots[key]
            self._fixed_port_check.SetValue(ticked)
            self._fixed_port_field.SetValue(text)
        self._port_shown = key
        label = vars(self).get("_fixed_port_label")
        if label is not None:
            label.SetLabel(self.main_window.i18n.t(self._fixed_port_label_key()))

    def _sync_fixed_port_field(self) -> None:
        """The fixed port is the bundled API's (WPPConnect's Node or the Neonize
        bridge): with the custom API on (the Connection page) it does nothing,
        so both controls are off."""
        self._follow_port_slot()
        bundled = self._bridge_engine_on() or not self._custom_api_on()
        self._fixed_port_check.Enable(bundled)
        self._fixed_port_field.Enable(bundled and self._fixed_port_check.GetValue())

    def _load_advanced_values(self) -> None:
        settings = self.main_window.settings
        self._log_level_choice.SetSelection(level_index(settings))
        self._set_port_slot("account", local_api_port.fixed_port(settings))
        self._load_unnamed_contacts_options()

    def _validate_advanced_values(self) -> bool:
        """A ticked fixed port must be a usable one; the field is focused and
        the reason said otherwise."""
        shown = vars(self).get("_port_shown", self._port_key())
        ticked, text = self._port_slots()["account" if shown == "neonize" else "neonize"]
        # The other engine's port, typed and then switched away from, is checked
        # too: dropped silently it would save as automatic.
        aside_invalid = ticked and local_api_port.parse_port(text) is None
        if not aside_invalid and (
                not self._fixed_port_check.GetValue() or not self._fixed_port_check.IsEnabled()
                or local_api_port.parse_port(self._fixed_port_field.GetValue()) is not None):
            # Unticked, off because the custom API is on, or usable: nothing to say.
            return True
        i18n = self.main_window.i18n
        wx.MessageBox(
            i18n.t("invalid_port"),
            i18n.t("error").format(app_name=self.main_window.app_name),
            wx.OK | wx.ICON_ERROR, self)
        self._notebook.SetSelection(self._notebook.FindPage(self._advanced_page))
        self._fixed_port_field.SetFocus()
        return False

    def _apply_advanced_values(self) -> None:
        """Save the per-account half of the page and apply the log level now."""
        section = self.main_window.settings.setdefault(log_level.SECTION, {})
        index = self._log_level_choice.GetSelection()
        section[log_level.KEY] = (
            log_level.LEVELS[index] if 0 <= index < len(log_level.LEVELS) else log_level.DEFAULT)
        # Only this account's own port: the bridge's is install-wide, saved with
        # the other install-wide choices (SettingsDialog._apply_install_wide_values).
        self.main_window.settings.setdefault(local_api_port.SECTION, {})[
            local_api_port.KEY] = self._port_of("account") or 0
        self._save_unnamed_contacts_options()
        log_level.apply_log_level(self.main_window.settings)

    def _refresh_advanced_labels(self) -> None:
        i18n = self.main_window.i18n
        self._log_level_label.SetLabel(i18n.t("advanced_log_level_label"))
        for index, label in enumerate(level_labels(i18n.t)):
            self._log_level_choice.SetString(index, label)
        self._fixed_port_check.SetLabel(i18n.t("advanced_fixed_port_check"))
        self._fixed_port_label.SetLabel(i18n.t("advanced_fixed_port_label"))
        if self._port_key() == "neonize":
            self._fixed_port_label.SetLabel(i18n.t("advanced_fixed_port_label_neonize"))
        self._wpp_all_updates_check.SetLabel(i18n.t("advanced_wpp_all_updates_check"))
        self._relabel_unnamed_contacts_options()
        self._export_logs_btn.SetLabel(i18n.t("advanced_export_logs_button"))
        self._import_local_history_btn.SetLabel(i18n.t("advanced_import_local_history_button"))

    def _on_import_local_history(self, event=None) -> None:
        from ui.dialogs.local_history_import_dialog import LocalHistoryImportDialog
        from ui.dialogs.settings_pages import dialog_owner
        owner = dialog_owner(self)
        dialog = LocalHistoryImportDialog(owner, self.main_window)
        exit_requested = False
        try:
            dialog.ShowModal()
            exit_requested = bool(getattr(dialog, "exit_requested", False))
        finally:
            dialog.Destroy()
        if exit_requested and isinstance(owner, wx.Dialog) and owner.IsModal():
            owner.EndModal(wx.ID_CANCEL)


def _bridge_run_folder():
    """The Neonize bridge's run folder (bridge.log), or None when this install
    has no bridge."""
    try:
        from core import neonize_bridge_process as bridge
        return bridge.run_dir(bridge.bridge_dir())
    except Exception:
        return None
