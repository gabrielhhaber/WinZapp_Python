"""WhatsApp settings > Privacy: the account's privacy choices kept on WhatsApp,
and its "Keep chats archived" (a Chats setting of WhatsApp's, kept there too).

A window of the "WhatsApp settings" category of SettingsDialog. Not WinZapp's
settings: these live on WhatsApp's servers, are reached through the local
server (main_window/whatsapp_privacy.py) and are applied with their own button,
so closing the window never discards anything.

Every call to the server runs on a worker thread and reports back through
``wx.CallAfter``: a call can take several seconds, and a frozen window is
indistinguishable from a crashed program for a screen-reader user. Results are
also spoken, because a changing static label is not announced on its own.

What is shown and sent is decided in core/whatsapp_privacy.py (no wx, tested).
The server is read the first time the window is opened (``load()``), not when
Settings opens.
"""

import threading

import wx

from core import whatsapp_privacy as privacy
from core.remote_privacy_events import (register_panel, event_state, observations_since,
                                        keep_archived_for_load, status_since)
from core.sync_lifecycle import capture_sync_context, sync_context_is_current
from core.type_ahead_controls import TypeAheadChoice


class WhatsAppPrivacyPanel(wx.ScrolledWindow):
    def __init__(self, parent, main_window):
        super().__init__(parent)
        self.main_window = main_window
        i18n = main_window.i18n
        self._i18n = i18n
        self._load_started = False  # load() runs once, whenever the page is entered
        self._loaded = None         # the six settings, once WhatsApp reported them
        self._status_loaded = None  # privacy.StatusPrivacy, or None if unreadable
        self._status_people = None  # list chosen in the picker; None = untouched
        self._keep_loaded = None    # "Keep chats archived" as WhatsApp reported it
        self.SetScrollRate(0, 20)
        self.SetMinSize((460, 420))
        self._build(i18n)
        # These panels sit on Settings pages now, and what they hold is sent to
        # WhatsApp by their own button, not by Settings' Apply: edits and loads
        # here must not reach the dialog's change tracking.
        for event in (wx.EVT_TEXT, wx.EVT_CHOICE, wx.EVT_CHECKBOX, wx.EVT_COMBOBOX):
            self.Bind(event, self._keep_event_here)
        register_panel(self)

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

    # ── Building ──────────────────────────────────────────────────────────────

    def _build(self, i18n):
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(wx.StaticText(self, label=i18n.t("wa_privacy_section_label")), 0, wx.ALL, 8)

        # Each dropdown is preceded by its own StaticText: NVDA reads the text
        # right before a control as that control's name.
        self._choices = {}
        for field in privacy.PRIVACY_FIELDS:
            sizer.Add(wx.StaticText(self, label=i18n.t(field.label_key)), 0,
                      wx.LEFT | wx.TOP | wx.RIGHT, 8)
            choice = TypeAheadChoice(
                self, choices=[i18n.t(label_key) for _value, label_key in field.options])
            choice.Disable()  # until WhatsApp has told us the current values
            self._choices[field.setting] = choice
            sizer.Add(choice, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        sizer.Add(wx.StaticText(self, label=i18n.t("wa_privacy_status_label")), 0,
                  wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._status_choice = TypeAheadChoice(
            self, choices=[i18n.t(label_key) for _value, label_key in privacy.STATUS_OPTIONS])
        self._status_choice.Disable()
        self._status_choice.Bind(wx.EVT_CHOICE, lambda event: self._refresh_status_controls())
        sizer.Add(self._status_choice, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self._status_people_button = wx.Button(
            self, label=i18n.t("wa_privacy_status_choose_button"))
        self._status_people_button.Disable()
        self._status_people_button.Bind(wx.EVT_BUTTON, self._on_choose_status_people)
        sizer.Add(self._status_people_button, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self._status_summary = wx.StaticText(self, label="")
        sizer.Add(self._status_summary, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.BOTTOM, 8)

        # WhatsApp's "Keep chats archived": WhatsApp lists it under Chats, and
        # it is kept on WhatsApp as these are, read and applied with them.
        sizer.Add(wx.StaticText(self, label=i18n.t("wa_chats_section_label")), 0,
                  wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._keep_archived_check = wx.CheckBox(self, label=i18n.t("wa_keep_archived_label"))
        self._keep_archived_check.Disable()
        sizer.Add(self._keep_archived_check, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self._keep_archived_check.SetHelpText(i18n.t("wa_keep_archived_hint"))
        self._keep_archived_hint = wx.StaticText(self, label=i18n.t("wa_keep_archived_hint"))
        self._keep_archived_hint.Wrap(420)
        sizer.Add(self._keep_archived_hint, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._message = wx.StaticText(self, label=i18n.t("wa_privacy_loading"))
        sizer.Add(self._message, 0, wx.ALL, 8)
        self._apply_button = wx.Button(self, label=i18n.t("wa_privacy_apply_button"))
        self._apply_button.Disable()
        self._apply_button.Bind(wx.EVT_BUTTON, self._on_apply)
        sizer.Add(self._apply_button, 0, wx.ALL, 8)

        self.SetSizer(sizer)

    # ── Loading ───────────────────────────────────────────────────────────────

    def load(self):
        """Read the account's privacy from WhatsApp (once, when first shown)."""
        if self._load_started:
            return
        self._load_started = True
        context = capture_sync_context(self.main_window)
        revision = event_state(self.main_window)["revision"]
        def work():
            answer = self.main_window.fetch_privacy_settings()
            keep = self.main_window.fetch_keep_chats_archived()
            wx.CallAfter(self._on_loaded, answer, keep, context, revision)

        threading.Thread(target=work, daemon=True, name="wa-privacy-read").start()

    def _show_keep_archived(self, keep):
        """The "Keep chats archived" box, as WhatsApp reported it (None: not read)."""
        self._keep_loaded = keep
        if keep is None:
            return
        self._keep_archived_check.SetValue(keep)
        self._keep_archived_check.Enable()
        self._apply_button.Enable()

    def _on_loaded(self, answer, keep=None, context=None, revision=None):
        if not self:  # closed while the server was still answering
            return
        if context is not None and not sync_context_is_current(self.main_window, context):
            return
        i18n = self._i18n
        if revision is not None:
            keep = keep_archived_for_load(self.main_window, revision, keep)
            observed_status = status_since(self.main_window, revision)
            if observed_status is not None:
                answer = dict(answer) if answer else None
                if answer is not None:
                    answer["status"] = observed_status
        self._show_keep_archived(keep)
        if not answer:
            self._message.SetLabel(i18n.t("wa_privacy_load_failed"))
            self._say(i18n.t("wa_privacy_load_failed"))
            return
        settings = dict(answer["settings"])
        if revision is not None:
            settings.update(observations_since(self.main_window, revision))
        if privacy.unreadable(settings):
            # WhatsApp answered, but with nothing this window understands.
            # Silent empty dropdowns look like a working tab that ignores you.
            message = i18n.t("wa_privacy_unreadable_msg")
            self._message.SetLabel(message)
            self._error_box(message)
            return
        self._loaded = dict(settings)
        for field in privacy.PRIVACY_FIELDS:
            choice = self._choices[field.setting]
            choice.SetSelection(privacy.option_index(field, settings.get(field.setting)))
            choice.Enable()
        notes = []
        if keep is None:
            notes.append(i18n.t("wa_keep_archived_unavailable"))
        unknown = privacy.unrecognized_fields(settings)
        if unknown:
            notes.append(i18n.t("wa_privacy_unrecognized_fields").format(
                settings=", ".join(i18n.t(field.label_key).replace("&", "")
                                   for field in unknown)))

        self._status_loaded = privacy.parse_status_privacy(answer.get("status"))
        if self._status_loaded is None:
            notes.append(i18n.t("wa_privacy_status_unavailable"))
        else:
            self._status_choice.SetSelection(
                privacy.status_option_index(self._status_loaded.setting))
            self._status_choice.Enable()
            self._refresh_status_controls()

        self._message.SetLabel("\n".join(notes))
        self._message.Wrap(420)
        self._apply_button.Enable()
        self.Layout()
        # A disabled Status choice just drops out of the Tab order, and the
        # dropdowns turning live is otherwise silent: say what happened.
        self._say(" ".join(notes) if notes else i18n.t("wa_privacy_loaded"))

    # ── Status audience ───────────────────────────────────────────────────────

    def _status_setting(self) -> str:
        index = self._status_choice.GetSelection()
        if not 0 <= index < len(privacy.STATUS_OPTIONS):
            return ""
        return privacy.STATUS_OPTIONS[index][0]

    def _shown_status_people(self):
        """The people the summary describes: the picker's choice when made,
        otherwise WhatsApp's own list when it is for the setting now chosen."""
        if self._status_people is not None:
            return self._status_people
        loaded = self._status_loaded
        if loaded is not None and loaded.setting == self._status_setting():
            return loaded.people  # None when WhatsApp's list could not be read
        return []

    def _refresh_status_controls(self):
        i18n = self._i18n
        setting = self._status_setting()
        needs_people = setting in (privacy.STATUS_EXCEPT, privacy.STATUS_ONLY)
        self._status_people_button.Enable(needs_people)
        if not needs_people:
            self._status_summary.SetLabel("")
            return
        people = self._shown_status_people()
        if people is None:
            self._status_summary.SetLabel(i18n.t("wa_privacy_status_list_unknown"))
        else:
            self._status_summary.SetLabel(
                i18n.t("wa_privacy_status_count").format(count=len(people)))
        self._status_summary.Wrap(420)

    def _on_choose_status_people(self, event):
        from ui.dialogs.status_audience_dialog import StatusAudienceDialog

        setting = self._status_setting()
        title_key = ("wa_privacy_status_title_except" if setting == privacy.STATUS_EXCEPT
                     else "wa_privacy_status_title_only")
        current = self._shown_status_people() or []
        dialog = StatusAudienceDialog(self, self.main_window, self._i18n.t(title_key), current)
        try:
            if dialog.ShowModal() == wx.ID_OK:
                self._status_people = dialog.chosen_jids()
        finally:
            dialog.Destroy()
        self._refresh_status_controls()
        self._status_people_button.SetFocus()
        self._say(self._status_summary.GetLabel())

    # ── Applying ──────────────────────────────────────────────────────────────

    def _on_apply(self, event):
        i18n = self._i18n
        chosen = {setting: choice.GetSelection() for setting, choice in self._choices.items()}
        changes = privacy.changed_privacy(self._loaded or {}, chosen)
        status = None
        if self._status_choice.IsEnabled() and self._status_setting():
            status = privacy.status_change(
                self._status_loaded, self._status_setting(), self._status_people,
                to_id=self.main_window.status_list_id)
        if privacy.status_needs_people(status):
            self._message.SetLabel(i18n.t("wa_privacy_status_need_contacts"))
            self._say(i18n.t("wa_privacy_status_need_contacts"))
            self._status_people_button.SetFocus()
            return
        keep = privacy.keep_archived_change(
            self._keep_loaded, self._keep_archived_check.GetValue())
        if not changes and status is None and keep is None:
            self._message.SetLabel(i18n.t("wa_privacy_nothing_changed"))
            self._say(i18n.t("wa_privacy_nothing_changed"))
            return

        self._apply_button.Disable()
        self._privacy_apply_revision = event_state(self.main_window)["revision"]
        self._message.SetLabel(i18n.t("wa_privacy_applying"))
        self._say(i18n.t("wa_privacy_applying"))
        mw = self.main_window

        def work():
            errors = {}
            for setting, value in changes:
                error = mw.set_privacy_setting(setting, value)
                if error:
                    errors[setting] = error
            # A setter that answered "success" may still have done nothing:
            # read the values back, and only believe what WhatsApp reports.
            sent = [(s, v) for s, v in changes if s not in errors]
            unconfirmed = []
            if sent:
                answer = mw.fetch_privacy_settings()
                unconfirmed = privacy.not_confirmed(
                    sent, answer["settings"] if answer else None)
            status_error = status_unconfirmed = None
            if status is not None:
                confirmed, status_error = mw.set_status_privacy(*status)
                status_unconfirmed = status_error is None and not confirmed
            keep_error = keep_unconfirmed = None
            if keep is not None:
                confirmed, keep_error = mw.set_keep_chats_archived(keep)
                keep_unconfirmed = keep_error is None and not confirmed
            wx.CallAfter(self._on_applied, changes, errors, unconfirmed,
                         status, status_error, status_unconfirmed,
                         keep, keep_error, keep_unconfirmed)

        threading.Thread(target=work, daemon=True, name="wa-privacy-write").start()

    def _on_applied(self, changes, errors, unconfirmed, status, status_error,
                    status_unconfirmed, keep=None, keep_error=None, keep_unconfirmed=None):
        if not self:
            return
        context = getattr(self, "_privacy_event_context", None)
        if context is not None and not sync_context_is_current(self.main_window, context):
            return
        i18n = self._i18n
        self._apply_button.Enable()
        confirmed, status_confirmed = privacy.apply_outcome(
            changes, errors, unconfirmed, status, status_error, status_unconfirmed)
        if self._loaded is not None:
            self._loaded.update(confirmed)  # confirmed by the read-back
            revision = getattr(self, "_privacy_apply_revision", None)
            if revision is not None:
                self._loaded.update(observations_since(self.main_window, revision))
        if status_confirmed:
            self._status_loaded = privacy.StatusPrivacy(status[0], tuple(status[1]))
            self._status_people = None
        revision = getattr(self, "_privacy_apply_revision", None)
        observed_status = (status_since(self.main_window, revision)
                           if revision is not None else None)
        if observed_status is not None and status_confirmed:
            self._status_loaded = privacy.parse_status_privacy(observed_status)
            self._status_choice.SetSelection(privacy.status_option_index(
                self._status_loaded.setting))
            self._status_people = None
        if keep is not None and keep_error is None and not keep_unconfirmed:
            self._keep_loaded = keep_archived_for_load(
                self.main_window, revision, keep) if revision is not None else keep

        # The field labels carry their Alt key ("&"); a message does not.
        labels = {field.setting: i18n.t(field.label_key).replace("&", "")
                  for field in privacy.PRIVACY_FIELDS}
        status_label = i18n.t("wa_privacy_status_label").replace("&", "")
        lines = [f"{labels.get(setting, setting)}: {error}" for setting, error in errors.items()]
        keep_label = i18n.t("wa_keep_archived_label").replace("&", "")
        if status_error:
            lines.append(f"{status_label}: {status_error}")
        if keep_error:
            lines.append(f"{keep_label}: {keep_error}")
        not_taken = [labels.get(s, s) for s in unconfirmed]
        if status_unconfirmed:
            not_taken.append(status_label)
        if keep_unconfirmed:
            not_taken.append(keep_label)
        if not_taken:
            # No error, and still nothing changed on WhatsApp: the case that
            # looks exactly like success. Name what did not stick.
            lines.append(i18n.t("wa_privacy_not_confirmed_msg").format(
                settings=", ".join(not_taken)))

        self._refresh_status_controls()
        if lines:
            self._message.SetLabel(i18n.t("wa_privacy_apply_partial_error"))
            self._error_box(i18n.t("wa_privacy_apply_partial_error") + "\n\n" + "\n".join(lines))
            return
        self._message.SetLabel(i18n.t("wa_privacy_apply_success"))
        self._say(i18n.t("wa_privacy_apply_success"))
