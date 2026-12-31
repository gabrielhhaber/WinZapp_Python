"""The on/off options at the end of the Local Transcription tab's language
block: keep the model loaded in memory, transcribe received voice messages on
their own, and the same choices for status updates (transcribe on arrival,
keep the result, Enter and Space transcribe) with the button that clears the
saved status transcriptions.

Kept out of transcription_tab.py, which is far past the size a mixin should
have. Each box mirrors one key of settings.json's "transcription" section, and
is written the way tests/test_settings_checkboxes_wiring.py can follow (a
literal section and key on both the load and the save side).
"""

from types import SimpleNamespace

import logging
import threading

import wx

from core import auto_transcription_mode as auto_mode
from core.checklist_control import ChecklistCtrl, RowSwitch
from core.transcription import auto_queue, gpu_gate, residency, vocabulary
from core.transcription import stored as stored_transcription
from core.type_ahead_controls import TypeAheadChoice
from ui.dialogs.settings_pages import dialog_owner

#: i18n keys of the automatic transcription choice, in auto_mode.MODES order.
AUTO_MODE_LABELS = ("conversation_auto_transcribe_none",
                    "conversation_auto_transcribe_local",
                    "conversation_auto_transcribe_online")


class AutoTranscriptionSwitch:
    """The local automatic transcription as a switch (GetValue/SetValue), over
    the three-way choice: on is the "this computer" entry. Turning it off
    while another entry is shown changes nothing."""

    def __init__(self, choice):
        self.choice = choice

    def GetValue(self) -> bool:
        return self.choice.GetSelection() == auto_mode.MODES.index(auto_mode.MODE_LOCAL)

    def SetValue(self, value) -> None:
        local = auto_mode.MODES.index(auto_mode.MODE_LOCAL)
        if value:
            self.choice.SetSelection(local)
        elif self.GetValue():
            self.choice.SetSelection(auto_mode.MODES.index(auto_mode.MODE_NONE))

    def SetFocus(self) -> None:
        self.choice.SetFocus()


#: (row key, i18n key of its sentence) of the advanced options checklist.
ADVANCED_ROWS = (
    ("keep_loaded", "transcription_keep_loaded_check"),
    ("no_dialog", "transcription_no_dialog_check"),
)

#: (row key, i18n key of its sentence) of the statuses checklist.
STATUS_ROWS = (
    ("auto", "transcription_status_auto_check"),
    ("enter", "transcription_status_enter_check"),
    ("cache", "transcription_status_cache_check"),
)


#: i18n keys of the busy graphics card choice, in gpu_gate.POLICIES order.
GPU_BUSY_LABELS = ("transcription_gpu_busy_wait", "transcription_gpu_busy_cpu",
                   "transcription_gpu_busy_gpu")


def any_age_box_shown(auto_on) -> bool:
    """Whether "however old they are" is on screen: only with the automatic
    transcription on, the only thing it changes."""
    return bool(auto_on)


class TranscriptionOptionsMixin:
    """`keep_model_loaded` and `auto_transcribe_received` for `SettingsDialog`."""

    def _build_transcription_advanced_options(self, page, sizer) -> None:
        """Keep the model loaded and transcribe without the progress window
        (a checklist), and the vocabulary: on the Whisper page."""
        i18n = self.main_window.i18n
        self._transcription_advanced_caption = wx.StaticText(
            page, label=i18n.t("transcription_advanced_caption"))
        sizer.Add(self._transcription_advanced_caption, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._transcription_advanced_list = ChecklistCtrl(
            page, [(key, i18n.t(text).replace("&", "")) for key, text in ADVANCED_ROWS],
            size=(-1, 70))
        self._transcription_advanced_list.on_changed(self._mark_dirty)
        sizer.Add(self._transcription_advanced_list, 0, wx.EXPAND | wx.ALL, 8)
        self._transcription_keep_loaded_check = RowSwitch(
            self._transcription_advanced_list, "keep_loaded")
        self._transcription_no_dialog_check = RowSwitch(
            self._transcription_advanced_list, "no_dialog")
        # The label right before its field, so it is the field's name. Names
        # and terms Whisper is told to expect (core/transcription/vocabulary.py);
        # kept in this account's settings only.
        self._transcription_vocabulary_label = wx.StaticText(
            page, label=i18n.t("transcription_vocabulary_label")
        )
        sizer.Add(self._transcription_vocabulary_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self._transcription_vocabulary_field = wx.TextCtrl(
            page, style=wx.TE_MULTILINE, size=(420, 80)
        )
        self._transcription_vocabulary_field.SetMaxLength(vocabulary.MAX_CHARS)
        sizer.Add(self._transcription_vocabulary_field, 0, wx.EXPAND | wx.ALL, 8)

    def _build_transcription_options(self, page, sizer) -> None:
        i18n = self.main_window.i18n
        # Off / on this computer / with the AI providers: one choice for the
        # two stored switches, which are never both on.
        self._transcription_auto_label = wx.StaticText(
            page, label=i18n.t("transcription_auto_mode_label"))
        sizer.Add(self._transcription_auto_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._transcription_auto_choice = TypeAheadChoice(
            page, choices=[i18n.t(key) for key in AUTO_MODE_LABELS])
        self._transcription_auto_choice.SetSelection(0)
        sizer.Add(self._transcription_auto_choice, 0, wx.ALL, 8)
        self._transcription_auto_check = AutoTranscriptionSwitch(
            self._transcription_auto_choice)
        self._auto_mode_before = auto_mode.MODE_NONE
        # Automatic transcription with the online providers (Settings >
        # Transcriptions & Descriptions) and this one would write two texts for
        # the same message: turning either on turns the other off, after asking.
        self._transcription_auto_choice.Bind(wx.EVT_CHOICE, self._on_local_auto_toggle)
        # However old the messages are: only while the box above is ticked
        # (shown and hidden with it, _sync_any_age_box).
        self._transcription_any_age_check = wx.CheckBox(
            page, label=i18n.t("transcription_auto_any_age_check")
        )
        sizer.Add(self._transcription_any_age_check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        # About the queue of the local automatic transcription; shown with it.
        self._transcription_resume_check = wx.CheckBox(
            page, label=i18n.t("transcription_auto_resume_check"))
        sizer.Add(self._transcription_resume_check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self._transcription_open_first_check = wx.CheckBox(
            page, label=i18n.t("transcription_auto_open_first_check"))
        sizer.Add(self._transcription_open_first_check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self._transcription_gpu_busy_label = wx.StaticText(
            page, label=i18n.t("transcription_gpu_busy_label"))
        sizer.Add(self._transcription_gpu_busy_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._transcription_gpu_busy_choice = TypeAheadChoice(
            page, choices=[i18n.t(key) for key in GPU_BUSY_LABELS])
        self._transcription_gpu_busy_choice.SetSelection(0)
        self._transcription_gpu_busy_choice.Bind(wx.EVT_CHOICE, self._on_gpu_busy_chosen)
        sizer.Add(self._transcription_gpu_busy_choice, 0, wx.ALL, 8)
        self._transcription_hold_check = wx.CheckBox(
            page, label=i18n.t("transcription_auto_hold_model_check"))
        sizer.Add(self._transcription_hold_check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self._transcription_announce_check = wx.CheckBox(
            page, label=i18n.t("transcription_auto_announce_check"))
        sizer.Add(self._transcription_announce_check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        # Only when pressed: old messages are never queued by themselves.
        self._transcription_scan_button = wx.Button(
            page, label=i18n.t("transcription_scan_button"))
        self._transcription_scan_button.Bind(wx.EVT_BUTTON, self._on_scan_untranscribed)
        sizer.Add(self._transcription_scan_button, 0, wx.ALL, 8)
        self._transcription_options_page = page
        # Only an AI page already built: one built later connects itself.
        ai_page = vars(self).get("_ai_page")
        if ai_page is not None:
            ai_page.confirm_replaces_local = self._confirm_online_replaces_local
            ai_page.on_auto_transcribe_changed = self._refresh_auto_choice

    def _build_transcription_status_options(self, page, sizer) -> None:
        """Status updates: three switches as a checklist, on the tab, with the
        button that clears their saved transcriptions."""
        i18n = self.main_window.i18n
        self._transcription_status_caption = wx.StaticText(
            page, label=i18n.t("transcription_status_caption"))
        sizer.Add(self._transcription_status_caption, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._transcription_status_list = ChecklistCtrl(
            page, [(key, i18n.t(text).replace("&", "")) for key, text in STATUS_ROWS],
            size=(-1, 90))
        self._transcription_status_list.on_changed(self._mark_dirty)
        sizer.Add(self._transcription_status_list, 0, wx.EXPAND | wx.ALL, 8)
        self._transcription_status_auto_check = RowSwitch(self._transcription_status_list, "auto")
        self._transcription_status_enter_check = RowSwitch(self._transcription_status_list, "enter")
        self._transcription_status_cache_check = RowSwitch(self._transcription_status_list, "cache")
        self._transcription_status_clear_btn = wx.Button(
            page, label=i18n.t("transcription_status_clear_btn")
        )
        self._transcription_status_clear_btn.Bind(
            wx.EVT_BUTTON, self._on_transcription_clear_status_cache
        )
        sizer.Add(self._transcription_status_clear_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

    def _on_gpu_busy_chosen(self, event) -> None:
        self._mark_dirty()
        event.Skip()

    def _on_scan_untranscribed(self, event) -> None:
        main = self.main_window
        if not auto_queue.enabled(main.settings):
            self._scan_message("transcription_scan_apply_first")
            return
        waiting = main.untranscribed_waiting()
        if waiting:
            if self._scan_question("transcription_scan_remove", count=waiting):
                main.drop_untranscribed()
            return
        main.output(main.i18n.t("transcription_scan_searching"))
        # Not disabled meanwhile: the focus is on it, and would be lost.
        if vars(self).get("_scanning_untranscribed"):
            return
        self._scanning_untranscribed = True

        def _search():
            try:
                found = main.find_untranscribed()
            except Exception as exc:
                logging.warning("[transcription] looking for old audio failed: %s",
                                type(exc).__name__)
                found = None
            wx.CallAfter(self._on_untranscribed_found, found)

        threading.Thread(target=_search, daemon=True,
                         name="winzapp-untranscribed-scan").start()

    def _on_untranscribed_found(self, found) -> None:
        if not self:
            return  # Settings was closed meanwhile.
        self._scanning_untranscribed = False
        if found is None:
            self._scan_message("transcription_scan_failed")
            return
        logging.info("[transcription] %d old message(s) without a transcription", len(found))
        if not found:
            self._scan_message("transcription_scan_none")
        elif self._scan_question("transcription_scan_confirm", count=len(found)):
            added = self.main_window.queue_untranscribed(found)
            self._scan_message("transcription_scan_queued", count=added)

    def _scan_message(self, key, **values) -> None:
        i18n = self.main_window.i18n
        wx.MessageBox(i18n.t(key).format(**values), i18n.t("settings_title"),
                      wx.OK | wx.ICON_INFORMATION, dialog_owner(self))

    def _scan_question(self, key, **values) -> bool:
        i18n = self.main_window.i18n
        return wx.MessageBox(
            i18n.t(key).format(**values), i18n.t("settings_title"),
            wx.YES_NO | wx.ICON_QUESTION, dialog_owner(self)) == wx.YES

    def _ask_replace_automatic(self, key) -> bool:
        i18n = self.main_window.i18n
        return wx.MessageBox(
            i18n.t(key), i18n.t("settings_title"), wx.YES_NO | wx.ICON_QUESTION,
            dialog_owner(self)
        ) == wx.YES

    def _on_local_auto_toggle(self, event) -> None:
        """An entry of the automatic transcription choice was picked. The
        entries exclude each other, so no question is asked when one replaces
        another (the arrow keys pass through the entries between two).
        "Online" asks the AI page's own consent question; the other entries
        turn the online switch off, whatever the entry shown before."""
        choice = self._transcription_auto_choice
        new = auto_mode.MODES[choice.GetSelection()]
        before = getattr(self, "_auto_mode_before", auto_mode.MODE_NONE)
        online_stored_on = self._automatic_transcriptions()[1]
        if new == auto_mode.MODE_ONLINE:
            if not online_stored_on and not self._turn_online_automatic_on():
                choice.SetSelection(auto_mode.MODES.index(before))
                self._sync_any_age_box()
                return
        elif online_stored_on:
            self._set_online_automatic(False)
        self._auto_mode_before = new
        self._sync_any_age_box()
        event.Skip()

    def _set_online_automatic(self, value) -> None:
        """The AI page's transcribe row, written like a person would; the
        page remembers the new state, so a later tick there is a change."""
        ai_page = self._ai_page
        ai_page.auto_transcribe.SetValue(value)
        ai_page._auto_before = set(ai_page.auto_list.get_checked())

    def _turn_online_automatic_on(self) -> bool:
        """The AI page's own question (the providers that will receive every
        voice message), as if its row had been ticked. False when declined."""
        ai_page = self._ai_page
        ai_page.auto_transcribe.SetValue(True)
        control = ai_page.auto_transcribe
        # The choice already left the local entry: nothing to replace here.
        ai_page._on_auto_toggle(SimpleNamespace(
            GetEventObject=lambda: control, Skip=lambda: None))
        ai_page._auto_before = set(ai_page.auto_list.get_checked())
        return control.GetValue()

    def _refresh_auto_choice(self) -> None:
        """Show what the two stored switches say, after the AI page's row
        changed or a value was loaded."""
        choice = vars(self).get("_transcription_auto_choice")
        if choice is None:
            return
        local, online = self._automatic_transcriptions()
        index = auto_mode.index_of(local, online)
        if choice.GetSelection() != index:
            choice.SetSelection(index)
        self._auto_mode_before = auto_mode.MODES[index]
        self._sync_any_age_box()

    def _sync_any_age_box(self) -> None:
        """"However old" means something only while the automatic
        transcription is on: shown with it, hidden without it."""
        boxes = [box for box in (
            vars(self).get("_transcription_any_age_check"),
            vars(self).get("_transcription_resume_check"),
            vars(self).get("_transcription_open_first_check"),
            vars(self).get("_transcription_gpu_busy_label"),
            vars(self).get("_transcription_gpu_busy_choice"),
            vars(self).get("_transcription_scan_button"),
            vars(self).get("_transcription_hold_check"),
            vars(self).get("_transcription_announce_check")) if box is not None]
        if not boxes:
            return
        shown = any_age_box_shown(self._transcription_auto_check.GetValue())
        changed = [box for box in boxes if box.IsShown() != shown]
        if changed:
            for box in changed:
                box.Show(shown)
            page = vars(self).get("_transcription_options_page")
            if page is not None:
                page.Layout()

    def _confirm_online_replaces_local(self) -> bool:
        """The online automatic transcription is being turned on: True when the
        local one is off, or is turned off now because the user agreed."""
        if not self._transcription_auto_check.GetValue():
            return True
        if not self._ask_replace_automatic("transcription_online_auto_replaces_local"):
            return False
        self._transcription_auto_check.SetValue(False)
        self._sync_any_age_box()
        return True

    def _automatic_transcriptions(self) -> tuple:
        """(local on, online on): the box of each page that was built, and
        for a page never opened what is stored, which it could not change.
        Reading a box of a page not built would build it in the middle of OK."""
        built = vars(self)
        local_box = built.get("_transcription_auto_check")
        if local_box is not None:
            local = local_box.GetValue()
        else:
            local = bool(self.main_window.settings.get("transcription", {})
                         .get("auto_transcribe_received", False))
        ai_page = built.get("_ai_page")
        if ai_page is not None:
            online = ai_page.auto_transcribe.GetValue()
        else:
            from app_paths import global_dir
            from app_settings import AppSettings
            from core.ai_media.config import preferences
            app = getattr(self.main_window, "_app_settings", None) or AppSettings(global_dir())
            online = bool(preferences(app).get("auto_transcribe"))
        return local, online

    def _validate_automatic_transcription(self) -> bool:
        """Refuse to save both automatic transcriptions on: they would write
        two texts for the same message, and a conversation's data window
        offers one of them (or none) to follow. Turning either on asks to turn
        the other off, but a settings.json from before that question can hold
        both."""
        local, online = self._automatic_transcriptions()
        if not (local and online):
            return True
        i18n = self.main_window.i18n
        wx.MessageBox(
            i18n.t("transcription_auto_both_on"),
            i18n.t("error").format(app_name=self.main_window.app_name),
            wx.OK | wx.ICON_ERROR, self)
        self._show_page(self._transcription_page, self._transcription_auto_check)
        return False

    def _on_transcription_clear_status_cache(self, event) -> None:
        """Delete the saved transcription of every status, after asking."""
        if getattr(self, "_transcription_status_clearing", False):
            return
        i18n = self.main_window.i18n
        if wx.MessageBox(
                i18n.t("transcription_status_clear_confirm"), i18n.t("settings_title"),
                wx.YES_NO | wx.ICON_QUESTION, self
        ) != wx.YES:
            return
        # One clear at a time, and not by disabling the button: it holds the
        # focus, and a disabled control says nothing to a screen reader.
        self._transcription_status_clearing = True

        def _done(count):
            if self:
                self._transcription_status_clearing = False
            key = ("transcription_clear_all_cache_none" if count == 0
                   else stored_transcription.clear_cache_message_key(count))
            self.main_window.speak_output.output(i18n.t(key).format(count=count or 0),
                                                 interrupt=True)

        self.main_window.clear_status_transcriptions(_done)

    def _load_transcription_options(self) -> None:
        section = self.main_window.settings.get("transcription", {})
        self._transcription_status_auto_check.SetValue(
            bool(section.get("auto_transcribe_statuses", False))
        )
        self._transcription_status_cache_check.SetValue(
            bool(section.get("status_cache_enabled", True))
        )
        self._transcription_status_enter_check.SetValue(bool(
            self.main_window.settings.get("user_interface", {}).get(
                "enter_transcribes_statuses", False
            )
        ))
        self._transcription_keep_loaded_check.SetValue(
            bool(section.get("keep_model_loaded", False))
        )
        self._transcription_auto_check.SetValue(
            bool(section.get("auto_transcribe_received", False))
        )
        self._transcription_any_age_check.SetValue(
            bool(section.get("auto_any_age", False))
        )
        self._transcription_resume_check.SetValue(
            bool(section.get("auto_resume_pending", False))
        )
        self._transcription_open_first_check.SetValue(
            bool(section.get("auto_open_chat_first", False))
        )
        self._transcription_hold_check.SetValue(
            bool(section.get("auto_hold_model", False))
        )
        self._transcription_announce_check.SetValue(
            bool(section.get("auto_announce_queue", False))
        )
        self._transcription_gpu_busy_choice.SetSelection(
            gpu_gate.POLICIES.index(gpu_gate.policy(self.main_window.settings)))
        self._refresh_auto_choice()
        self._transcription_no_dialog_check.SetValue(
            bool(section.get("run_without_dialog", False))
        )
        stored_vocabulary = section.get("vocabulary", "")
        # ChangeValue: loading is not an edit (SetValue fires EVT_TEXT).
        self._transcription_vocabulary_field.ChangeValue(
            stored_vocabulary if isinstance(stored_vocabulary, str) else ""
        )

    def _apply_transcription_options(self) -> None:
        section = self.main_window.settings.setdefault("transcription", {})
        section["keep_model_loaded"] = self._transcription_keep_loaded_check.GetValue()
        section["auto_transcribe_received"] = self._transcription_auto_check.GetValue()
        section["auto_any_age"] = self._transcription_any_age_check.GetValue()
        section["auto_resume_pending"] = self._transcription_resume_check.GetValue()
        section["auto_open_chat_first"] = self._transcription_open_first_check.GetValue()
        section["auto_hold_model"] = self._transcription_hold_check.GetValue()
        section["auto_announce_queue"] = self._transcription_announce_check.GetValue()
        section["auto_gpu_busy"] = gpu_gate.POLICIES[
            max(self._transcription_gpu_busy_choice.GetSelection(), 0)]
        section["run_without_dialog"] = self._transcription_no_dialog_check.GetValue()
        # Written only when there is something, or something to clear: a user
        # who never used it keeps a settings file without the key.
        typed_vocabulary = self._transcription_vocabulary_field.GetValue().strip()
        if typed_vocabulary or "vocabulary" in section:
            section["vocabulary"] = typed_vocabulary
        section["auto_transcribe_statuses"] = self._transcription_status_auto_check.GetValue()
        section["status_cache_enabled"] = self._transcription_status_cache_check.GetValue()
        self.main_window.settings.setdefault("user_interface", {})[
            "enter_transcribes_statuses"
        ] = self._transcription_status_enter_check.GetValue()
        # Takes effect now, not at the next launch: turning it on cancels the
        # pending release, turning it off starts the idle clock.
        residency.residency.configure(residency.keep_loaded_from_settings(
            self.main_window.settings
        ))
        # A paused automatic queue tries again: this tab is where what paused
        # it is fixed (auto_transcription.transcription_settings_applied).
        applied = getattr(self.main_window, "transcription_settings_applied", None)
        if callable(applied):
            applied()

    def _refresh_transcription_options_labels(self) -> None:
        i18n = self.main_window.i18n
        self._transcription_advanced_caption.SetLabel(i18n.t("transcription_advanced_caption"))
        for index, (_key, text) in enumerate(ADVANCED_ROWS):
            self._transcription_advanced_list.set_label(index, i18n.t(text).replace("&", ""))
        self._transcription_auto_label.SetLabel(i18n.t("transcription_auto_mode_label"))
        selected = self._transcription_auto_choice.GetSelection()
        for index, key in enumerate(AUTO_MODE_LABELS):
            self._transcription_auto_choice.SetString(index, i18n.t(key))
        self._transcription_auto_choice.SetSelection(selected)
        self._transcription_any_age_check.SetLabel(
            i18n.t("transcription_auto_any_age_check")
        )
        self._transcription_resume_check.SetLabel(
            i18n.t("transcription_auto_resume_check"))
        self._transcription_open_first_check.SetLabel(
            i18n.t("transcription_auto_open_first_check"))
        self._transcription_gpu_busy_label.SetLabel(i18n.t("transcription_gpu_busy_label"))
        busy_selected = self._transcription_gpu_busy_choice.GetSelection()
        for index, key in enumerate(GPU_BUSY_LABELS):
            self._transcription_gpu_busy_choice.SetString(index, i18n.t(key))
        self._transcription_gpu_busy_choice.SetSelection(busy_selected)
        self._transcription_scan_button.SetLabel(i18n.t("transcription_scan_button"))
        self._transcription_hold_check.SetLabel(i18n.t("transcription_auto_hold_model_check"))
        self._transcription_announce_check.SetLabel(
            i18n.t("transcription_auto_announce_check"))
        self._transcription_vocabulary_label.SetLabel(
            i18n.t("transcription_vocabulary_label")
        )
        self._transcription_status_caption.SetLabel(i18n.t("transcription_status_caption"))
        for index, (_key, text) in enumerate(STATUS_ROWS):
            self._transcription_status_list.set_label(index, i18n.t(text).replace("&", ""))
        self._transcription_status_clear_btn.SetLabel(
            i18n.t("transcription_status_clear_btn")
        )
