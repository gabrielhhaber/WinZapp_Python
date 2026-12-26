"""
WinZapp – Conversation / Group Data Dialog
==========================================
Opens a modal dialog showing WhatsApp-style information about a chat.

* For personal chats  → a read-only text control with profile data.
* For groups          → a wx.Notebook with three tabs:
    – Overview        (name, description, creation date, size)
    – Participants    (wx.ListCtrl with name / phone / admin flag)
    – Media           (the group's media messages, filtered by type)
    – Starred         (its starred messages; ui/dialogs/conversation_starred_tab.py)

Profile / group data is fetched from the WPPConnect Server in a background
thread after the dialog opens; the controls are updated via wx.CallAfter.
Screen-reader accessibility is achieved through standard wxPython controls
and proper label association — no visual-only information is presented.
"""

from ui.dialogs.contact_removal import delete_contact_with_confirmation
from ui.dialogs.rename_bot_chat import ask_bot_chat_name
from ui.shortcut_bindings import command_key_event
from ui.shortcut_bindings import refresh_popup_shortcuts
import logging
import os
import threading
import time
from datetime import datetime
import wx

from ui.optional_button import OptionalButton
import wx.adv
from core import bot_chat_rename, conversation_auto_ai, phone_contacts
from core.transcription import auto_queue
from core.chat_notices import encryption_lines
from core.chat_settings import chat_settings_lines
from core.contact_details import advanced_privacy_lines, contact_details_lines
from core.contact_identity import contact_identity_lines
from core.group_operations import group_permissions
from ui.dialogs.common_groups_tab import CommonGroupsTabMixin
from ui.dialogs.conversation_starred_tab import ConversationStarredTabMixin
from ui.dialogs.conversation_media_search import search_media
from core.media_tab_status import is_repeat, media_status_key
from core.group_media_history import load_media_records
from core.ordered_db_writes import hide_pending_deletes, pending_snapshot
from core.media_tab_order import (
    DEFAULT_MEDIA_SORT, MEDIA_SORT_ORDERS, media_file_size, sort_media_messages,
)
from ui.dialogs.labelled_control import add_labelled
from core.starred_list import StarredEntry
from ui.dialogs.personal_presence import presence_line, stop_personal_presence, track_personal_presence
from ui.dialogs.personal_presence_reader import capture_personal_reader_visit
from main_window.contact_details import fetch_contact_details
from main_window.identity_rules import participant_digits
from main_window.member_tags import fetch_member_tags
from main_window.profile_presence import refresh_dialog_presence
from ui.accessible import AccessibleSaveAs, split_mnemonic
from core.utils import (
    format_number, GROUP_MEDIA_TYPES, GROUP_MEDIA_FILTERS,
    filter_group_media, filter_group_media_by_download, media_cache_id,
    group_media_category,
)
from core.locale_format import get_datetime_format
# Imported for the "baixada / nao baixada" scan below: the two places a
# message's media can be cached are defined once, next to the code that writes
# and renames those files. conversations.py only imports this module inside a
# function, so this direction of the pair is not a cycle.
from ui.conversations import local_media_cache_paths
from ui.conversation_panel.message_list import enter_transcribes
from ui.conversation_panel.copy_target import copy_method_for_message
from app_paths import data_path
from core.alert_tones import CUSTOM_PATH_CHECK_DELAY_MS, alert_tone_previewable
from core.message_time import in_seconds
from ui.dialogs.conversation_edit_alerts import show_edit_alerts
from ui.dialogs.contact_safety import ContactSafetyMixin
from ui.dialogs.member_tags_tab import MemberTagsMixin
from ui.dialogs.sound_file_picker import browse_label, pick_sound_file
from core.sound_system import (
    discover_alert_tone_choices, resolve_alert_tone_path, AlertPreviewController,
)
from core.type_ahead_controls import TypeAheadChoice, TypeAheadComboBox


# The message actions the Media tab offers, with the accelerator each one
# already has in the conversation's own context menu. One table so the label
# and the key binding below cannot drift apart — the menu used to advertise no
# shortcut at all, and the keys did nothing on this list.
_MEDIA_MENU_ACTIONS = (
    ("reply_message",     "Alt+R",          "_on_menu_reply"),
    ("forward_message",   "Ctrl+Shift+E",   "_on_menu_forward"),
    ("react_to_message",  "Ctrl+Shift+R",   "_on_menu_react"),
    ("copy_message_text", "Ctrl+C",         "_on_menu_copy_message"),
    ("star_message",      "Ctrl+Shift+O",   "_on_menu_star"),
    ("message_data",      "Alt+Shift+D",    "_on_menu_message_data"),
)


def _participant_is_me(p_jid: str, my_phone_digits: str, my_lid_digits: str, phone_digits_equivalent) -> bool:
    """True if participant JID *p_jid* is the current user, matching either
    their phone JID (tolerating the Brazilian 8/9-digit variant via
    *phone_digits_equivalent*, e.g. MainWindow._phone_digits_equivalent) or
    their @lid JID (exact digit match — @lid digits are an opaque device
    identifier, not a phone number, so no digit-count tolerance applies).

    Stricter on purpose than identity_rules.group_participant_is_me: an id
    with no suffix, or an @lid whose digits equal the phone number, is not
    the user here, because this decides who gets the admin buttons."""
    p_digits = participant_digits(p_jid)
    if not p_digits:
        return False
    if p_jid.endswith("@lid"):
        return bool(my_lid_digits and p_digits == my_lid_digits)
    if p_jid.endswith(("@s.whatsapp.net", "@c.us")):
        return bool(my_phone_digits and phone_digits_equivalent(p_digits, my_phone_digits))
    return False


def unresolved_participant_lids(participants, lid_to_phone) -> list:
    """The @lid participant JIDs with no phone mapping yet, in list order.

    These are what resolve_lid_jids_via_api() is asked about, and each one
    costs a /contact/pn-lid round trip, often a profile round trip after it,
    and a fixed 0.5 s throttle — about 0.6 s apiece, measured on a real
    install. Deduplicated, because a malformed response listing someone twice
    would otherwise pay that twice.
    """
    seen = set()
    result = []
    for p in participants or []:
        if not isinstance(p, dict):
            continue
        p_jid = p.get("id", "")
        if (isinstance(p_jid, str) and p_jid.endswith("@lid")
                and p_jid not in lid_to_phone and p_jid not in seen):
            seen.add(p_jid)
            result.append(p_jid)
    return result


def _fmt_ts(ts, i18n):
    """Format a Unix timestamp to a localised date string."""
    if not ts:
        return ""
    try:
        ts_val = in_seconds(int(ts))
        dt = datetime.fromtimestamp(ts_val)
        return dt.strftime(get_datetime_format(i18n.t("datetime_fmt")))
    except Exception:
        return str(ts)


class ConversationDataDialog(ConversationStarredTabMixin, CommonGroupsTabMixin,
                             ContactSafetyMixin, MemberTagsMixin, wx.Dialog):
    """
    Shows conversation or group metadata in an accessible modal dialog.

    Parameters
    ----------
    main_window : MainWindow
    chat        : dict  – the chat entry from main_window.chats
    """

    def __init__(self, main_window, chat, initial_tab=None):
        self._mw   = main_window
        capture_personal_reader_visit(self)
        self._chat = chat
        self._i18n = main_window.i18n

        jid  = chat.get("remoteJid", "")
        is_group = jid.endswith("@g.us")
        if is_group:
            # _resolve_contact_name() always returns None for groups (no
            # address-book entry) and pushName is never populated for group
            # chats — the real group name lives in chat["name"]/["subject"].
            # Without checking those first, the title fell through to
            # format_number(jid), which read the raw group JID digits aloud
            # via NVDA instead of the group's name.
            name = (
                chat.get("name")
                or chat.get("subject")
                or main_window.find_name_through_messages(chat)
                or main_window.i18n.t("unknown_group")
            )
        else:
            name = (
                main_window._resolve_contact_name(chat)
                or main_window.find_name_through_messages(chat)
                or chat.get("pushName", "")
                or format_number(jid)
            )
        self._jid    = jid
        self._name   = name
        # True while a synced contact is being removed from WhatsApp, so a
        # second press of Delete starts nothing (_on_delete_contact()).
        self._deleting_contact = False
        self._is_group = is_group
        # Parallel lists describing each participant row, populated by
        # _populate_group(). Index matches the row index in _part_list.
        self._participant_jids: list = []
        self._participant_names: list = []
        self._participant_is_admin: list = []
        self._participant_is_own: list = []
        # The JID each row was built from, exactly as /group-info returned it
        # — what _refresh_participant_rows() re-resolves once the background
        # @lid resolution has learned more (see _resolve_participant_lids()).
        self._participant_raw_jids: list = []
        # Set when the dialog is destroyed. Read by the background thread,
        # which has no other thread-safe way to know nobody is looking any
        # more and should stop spending API calls on this dialog's behalf.
        self._closed = threading.Event()
        # False until _populate_group() confirms the current user is a
        # group admin — the participant administration menu stays disabled
        # until then, so a click landing before the background fetch
        # finishes can't reach an action that isn't actually available.
        self._user_is_admin = False
        self._user_can_edit_group = False
        self._group_subject     = name if is_group else ""
        self._group_description = ""

        super().__init__(
            main_window, title=self._dialog_title(name),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self._build_ui()
        if initial_tab == "media":
            self._notebook.SetSelection(self._media_page_index)
            # SetSelection raises no page-changed event; say loading once shown.
            wx.CallAfter(self._announce_media_status)
        self.SetSize((500, 640))
        self.CentreOnParent()
        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_window_destroy)

        # Fetch data in background after the dialog is shown.
        threading.Thread(target=self._fetch_data, daemon=True, name="conversation_data_dialog-fetch_data").start()

    def _dialog_title(self, name: str) -> str:
        """The window title, name first: a screen reader announces the title
        on every focus change, so whose data this is has to come before the
        boilerplate rather than after it."""
        title_key = "group_data" if self._is_group else "conversation_data"
        return f"{name} | {self._i18n.t(title_key)}"

    def _apply_subject_to_title(self, subject: str) -> None:
        """Retitle the dialog once the group's name has changed under it."""
        if not subject or subject == self._name:
            return
        self._name = subject
        self.SetTitle(self._dialog_title(subject))

    def Destroy(self):
        # Marked here, not only on EVT_WINDOW_DESTROY: a top-level window's
        # Destroy() is deferred to the next idle cycle, so the event arrives
        # late, and the background resolution kept going for another whole
        # chunk after the dialog was gone — caught running the real dialog in
        # CI. The event stays as the net for destruction that does not come
        # through here (the parent being destroyed first).
        self._closed.set()
        stop_personal_presence(self)
        self._hand_over_starred_choice()
        return super().Destroy()

    def _on_window_destroy(self, event):
        # wxWindowDestroyEvent propagates up from every child as well; only
        # the dialog's own destruction means nobody is looking any more.
        if event.GetEventObject() is self:
            self._closed.set()
            stop_personal_presence(self)
            pending = getattr(self, "_sound_path_check", None)
            if pending is not None:
                pending.Stop()
        event.Skip()

    def _on_back_button(self, event):
        if hasattr(self, "_sound_preview"):
            self._sound_preview.stop()
        event.Skip()

    def _on_dialog_char_hook(self, event):
        # Enter on the Starred messages list opens the message; without this
        # the dialog presses its default button instead.
        if hasattr(self, "_starred_list") and self._starred_enter_hook(event):
            return
        if event.GetKeyCode() == wx.WXK_ESCAPE and hasattr(self, "_sound_preview"):
            self._sound_preview.stop()
        event.Skip()

    # ── UI construction ───────────────────────────────────────────────────────

    def _build_ui(self):
        panel = wx.Panel(self)
        outer = wx.BoxSizer(wx.VERTICAL)

        # wx.ID_CANCEL makes Esc close the dialog via the standard wx mechanism.
        back_btn = wx.Button(panel, wx.ID_CANCEL, label=self._i18n.t("back_btn"))
        outer.Add(back_btn, 0, wx.ALL, 8)
        # wx's built-in Esc-to-cancel calls EndModal directly — it never goes
        # through this button's click event — so stop any playing sound
        # preview via a char hook too, not just the button handler.
        back_btn.Bind(wx.EVT_BUTTON, self._on_back_button)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_dialog_char_hook)

        if self._is_group:
            self._build_group_ui(panel, outer)
        else:
            self._build_personal_ui(panel, outer)

        panel.SetSizer(outer)
        dlg_sizer = wx.BoxSizer(wx.VERTICAL)
        dlg_sizer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(dlg_sizer)

    def _build_personal_ui(self, panel, outer):
        """wx.Notebook with Overview and Media, mirroring the group dialog.

        WhatsApp itself offers a media list for one-to-one chats, and this used
        to be a single flat page — so the same conversation had two entirely
        different dialogs depending on whether it was a group. The tabs are the
        group dialog's, minus Participants, and they are built by the same
        methods rather than by copies: someone who has learned this dialog in a
        group finds the same tab order, the same control order and the same
        shortcuts here, which is the whole point of matching the format.
        """
        self._notebook = wx.Notebook(panel)

        # ── Overview tab ─────────────────────────────────────────────────────
        overview_page = wx.Panel(self._notebook)
        ov_sizer = wx.BoxSizer(wx.VERTICAL)

        info_label = wx.StaticText(
            overview_page, label=self._i18n.t("conversation_data_overview_label")
        )
        ov_sizer.Add(info_label, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 8)

        self._info_ctrl = wx.TextCtrl(
            overview_page,
            value=self._i18n.t("loading"),
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP,
        )
        ov_sizer.Add(
            self._info_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8
        )
        self._add_profile_picture_button(overview_page, ov_sizer)

        # "Add contact local" / "Edit contact" + "Delete contact" — shown for
        # non-group chats only. Which pair depends on whether a local
        # contact (NewContactDialog, isSaved=True) already exists for this
        # number: showing "Add contact" again over an existing local entry
        # invited re-creating it from scratch instead of editing/removing it.
        #
        # _contact_panel is the page, not the dialog panel: the buttons are
        # rebuilt into it whenever the local contact changes, and parenting
        # them anywhere else would draw them outside the tab.
        self._contact_panel = overview_page
        self._contact_action_sizer = wx.BoxSizer(wx.VERTICAL)
        jid = self._jid
        if not jid.endswith("@g.us"):
            ov_sizer.Add(self._contact_action_sizer, 0, wx.EXPAND)
            self._populate_contact_action_buttons()

        add_to_group_btn = OptionalButton(
            overview_page, self._mw, "chat_info", "contact_data_add_to_group_btn",
            label=self._i18n.t("contact_data_add_to_group_btn")
        )
        add_to_group_btn.Bind(wx.EVT_BUTTON, self._on_add_to_group)
        ov_sizer.Add(add_to_group_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._build_sound_picker(overview_page, ov_sizer)
        self._build_auto_ai_options(overview_page, ov_sizer)
        self._add_edit_alerts_button(overview_page, ov_sizer)
        self._add_contact_safety_buttons(overview_page, ov_sizer)

        overview_page.SetSizer(ov_sizer)
        self._notebook.AddPage(overview_page, self._i18n.t("group_overview_tab"))

        # ── Media tab ────────────────────────────────────────────────────────
        # Same builder the group dialog uses. The tab labels are the
        # "group_*" i18n keys on purpose: their values are already generic
        # ("Visão geral", "Mídia"), and a second key with the same text would
        # be one more thing for the locales to drift on.
        self._build_media_tab()
        self._build_starred_tab()

        # Last, so Overview, Media and Starred keep the positions people already know.
        self._build_common_groups_tab()

        outer.Add(self._notebook, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

    def _add_profile_picture_button(self, page, sizer):
        """"Profile picture" (Alt+F), right after the Overview text."""
        self._profile_picture_btn = OptionalButton(
            page, self._mw, "chat_info", "profile_picture_btn",
            label=self._i18n.t("profile_picture_btn")
        )
        self._profile_picture_btn.Bind(wx.EVT_BUTTON, self._on_profile_picture)
        sizer.Add(self._profile_picture_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

    def _add_edit_alerts_button(self, page, sizer):
        """"Edited messages": this conversation's sounds and announcements
        for edits (ui/dialogs/conversation_edit_alerts.py)."""
        button = OptionalButton(
            page, self._mw, "chat_info", "edit_alerts_button",
            label=self._i18n.t("edit_alerts_button"))
        button.Bind(wx.EVT_BUTTON, lambda _e: show_edit_alerts(self, self._mw, self._jid, self._name))
        sizer.Add(button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

    def _on_profile_picture(self, event):
        from ui.dialogs.profile_picture_dialog import show_profile_picture
        show_profile_picture(
            self, self._mw, self._jid, self._name, self._profile_picture_btn
        )

    def _build_sound_picker(self, panel, sizer):
        """Per-conversation notification sound override: a combobox (Default
        + Alert 1..N + Custom) plus a custom-path field shown only when
        "Custom" is selected. "Default" here means "use the private/group
        default from Settings > Alert Tones", unlike the same word on that
        settings tab (which means the bundled message_background.ogg).
        """
        i18n = self._i18n
        self._sound_label = wx.StaticText(panel, label=i18n.t("conversation_sound_label"))
        sizer.Add(self._sound_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)

        active_pack = self._mw.get_active_sound_pack()
        discovered = discover_alert_tone_choices(active_pack, self._mw._default_sound_pack)
        self._sound_choice_keys = ["default"] + [key for key, _label in discovered] + ["custom"]
        sound_choice_labels = [i18n.t("alert_tone_default")] + [
            label for _key, label in discovered
        ] + [i18n.t("alert_tone_custom")]
        self._sound_combo = TypeAheadComboBox(
            panel, style=wx.CB_READONLY, choices=sound_choice_labels
        )
        sizer.Add(self._sound_combo, 0, wx.EXPAND | wx.ALL, 8)

        # Own label keys, with a mnemonic: the generic preview_sound_* pair is
        # shown twice on Settings > Alert Tones, where one letter cannot serve
        # both buttons.
        self._sound_preview_btn = wx.Button(
            panel, label=i18n.t("conversation_sound_preview_play"))
        sizer.Add(self._sound_preview_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self._sound_preview = AlertPreviewController(
            self._mw, self._sound_preview_btn, self._resolve_conv_sound_preview_path,
            play_label_key="conversation_sound_preview_play",
            stop_label_key="conversation_sound_preview_stop",
        )

        self._sound_custom_label = wx.StaticText(
            panel, label=i18n.t("conversation_sound_custom_path_label")
        )
        sizer.Add(self._sound_custom_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._sound_custom_field = wx.TextCtrl(panel, style=wx.TE_DONTWRAP)
        sizer.Add(self._sound_custom_field, 0, wx.EXPAND | wx.ALL, 8)
        self._sound_browse_btn = wx.Button(panel, label=browse_label(i18n))
        sizer.Add(self._sound_browse_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        conv_cfg = self._mw.settings.get("conversation_sounds", {}).get(self._jid) or {}
        try:
            idx = self._sound_choice_keys.index(conv_cfg.get("choice", "default"))
        except ValueError:
            idx = 0
        self._sound_combo.SetSelection(idx)
        self._sound_custom_field.SetValue(conv_cfg.get("custom_path", ""))
        self._update_sound_custom_field_state()

        self._sound_combo.Bind(wx.EVT_COMBOBOX, self._on_conv_sound_changed)
        self._sound_custom_field.Bind(wx.EVT_TEXT, self._on_conv_sound_custom_path_changed)
        self._sound_browse_btn.Bind(wx.EVT_BUTTON, self._on_conv_sound_browse)

    def _build_auto_ai_options(self, panel, sizer):
        """The conversation's own say over the automatic transcription and
        description. Saved at once, like the sound.

        The transcription is one group of three options (none, online, local):
        two boxes let both be ticked, and the local and the online
        transcription then competed for the same message. Until the user picks
        one here the group shows what the conversation does now, from the
        install-wide options (Settings > Transcription, Settings >
        Transcriptions & Descriptions); a pick is this conversation's choice
        for good, and can turn the automatic transcription on for it while
        the option is off (core/conversation_auto_ai.transcription_mode()).
        The describe box keeps its old meaning: "may act here" while the
        option is on."""
        i18n = self._i18n
        jid = self._mw._normalize_jid(self._jid)
        settings = self._mw.settings
        self._auto_transcribe_radio = wx.RadioBox(
            panel,
            label=i18n.t("conversation_auto_transcribe_label"),
            choices=[
                i18n.t("conversation_auto_transcribe_none"),
                i18n.t("conversation_auto_transcribe_online"),
                i18n.t("conversation_auto_transcribe_local"),
            ],
            majorDimension=1,
            style=wx.RA_SPECIFY_COLS,
        )
        mode = conversation_auto_ai.transcription_mode(
            settings, jid, auto_queue.enabled(settings), self._online_auto_transcribe())
        self._auto_transcribe_radio.SetSelection(conversation_auto_ai.TRANSCRIPTION_MODES.index(mode))
        sizer.Add(self._auto_transcribe_radio, 0, wx.EXPAND | wx.ALL, 8)
        self._auto_describe_check = wx.CheckBox(
            panel, label=i18n.t("conversation_auto_describe_check"))
        self._auto_describe_check.SetValue(
            conversation_auto_ai.allowed(settings, jid, conversation_auto_ai.DESCRIBE))
        sizer.Add(self._auto_describe_check, 0, wx.ALL, 8)
        self._auto_transcribe_radio.Bind(wx.EVT_RADIOBOX, self._on_auto_transcription_changed)
        self._auto_describe_check.Bind(wx.EVT_CHECKBOX, self._on_auto_ai_changed)

    def _online_auto_transcribe(self) -> bool:
        """Settings > Transcriptions & Descriptions > "transcribe automatically"
        (install-wide); False when it cannot be read."""
        try:
            return bool(self._mw._ai_media_preferences().get("auto_transcribe"))
        except Exception:
            return False

    def _on_auto_transcription_changed(self, event):
        mode = conversation_auto_ai.TRANSCRIPTION_MODES[self._auto_transcribe_radio.GetSelection()]
        conversation_auto_ai.set_transcription_mode(
            self._mw.settings, self._mw._normalize_jid(self._jid), mode)
        self._mw._schedule_save_settings()
        event.Skip()

    def _on_auto_ai_changed(self, event):
        conversation_auto_ai.set_allowed(
            self._mw.settings, self._mw._normalize_jid(self._jid), conversation_auto_ai.DESCRIBE,
            self._auto_describe_check.GetValue())
        self._mw._schedule_save_settings()
        event.Skip()

    def _resolve_conv_sound_preview_path(self) -> str:
        """Resolve whatever the sound combo currently has selected to an
        absolute path, for the preview button. "Padrão" resolves through the
        private/group Alert Tones default — same as what would actually play
        — not literally message_background.ogg."""
        idx = self._sound_combo.GetSelection()
        if idx == wx.NOT_FOUND or idx >= len(self._sound_choice_keys):
            return ""
        choice = self._sound_choice_keys[idx]
        active_pack = self._mw.get_active_sound_pack()
        default_pack = self._mw._default_sound_pack
        if choice == "default":
            is_group = self._jid.endswith("@g.us")
            tones = self._mw.settings.get("alert_tones", {})
            type_key = "group" if is_group else "private"
            type_choice = tones.get(type_key, "default")
            type_custom = tones.get(f"{type_key}_custom_path", "")
            return resolve_alert_tone_path(active_pack, default_pack, type_choice, type_custom)
        return resolve_alert_tone_path(active_pack, default_pack, choice, self._sound_custom_field.GetValue().strip())

    def _on_conv_sound_browse(self, event):
        path = pick_sound_file(self, self._mw.i18n, self._sound_custom_field.GetValue())
        if path:
            self._sound_custom_field.SetValue(path)
            self._sound_custom_field.SetFocus()

    def _update_sound_custom_field_state(self):
        is_custom = self._sound_combo.GetSelection() == len(self._sound_choice_keys) - 1
        self._sound_custom_label.Show(is_custom)
        self._sound_custom_field.Show(is_custom)
        self._sound_browse_btn.Show(is_custom)
        self._update_sound_preview_visibility()
        self._sound_custom_label.GetParent().Layout()

    def _update_sound_preview_visibility(self):
        """Show the preview button only when there is a sound to play.

        With "Personalizado" and no existing file in the path field, the
        button used to stay and answer a press with an error box.
        """
        if not self._sound_preview_btn:
            return  # the dialog closed while a delayed check was pending
        idx = self._sound_combo.GetSelection()
        choice = (self._sound_choice_keys[idx]
                  if 0 <= idx < len(self._sound_choice_keys) else "default")
        show = alert_tone_previewable(choice, self._sound_custom_field.GetValue())
        if show == self._sound_preview_btn.IsShown():
            return
        if not show:
            self._sound_preview.stop()
        self._sound_preview_btn.Show(show)
        self._sound_preview_btn.GetParent().Layout()

    def _save_conv_sound(self):
        """Persist the per-conversation sound override immediately.

        Unlike the Settings dialog, this never blocks or validates the
        custom path — an invalid path just falls back to the type default
        at playback time (see MainWindow._resolve_background_sound_path).
        """
        choice = self._sound_choice_keys[self._sound_combo.GetSelection()]
        custom_path = self._sound_custom_field.GetValue().strip()
        self._mw.settings.setdefault("conversation_sounds", {})[self._jid] = {
            "choice": choice,
            "custom_path": custom_path,
        }
        cache = getattr(self._mw, "_notification_sound_cache", None)
        if cache is not None:
            cache.clear()

    def _on_conv_sound_changed(self, event):
        self._update_sound_custom_field_state()
        self._save_conv_sound()
        self._mw._schedule_save_settings()
        # Changing the selection invalidates whatever was previewing.
        self._sound_preview.stop()

    def _on_conv_sound_custom_path_changed(self, event):
        self._save_conv_sound()
        # Re-armed on each keystroke, so the check runs once typing pauses.
        pending = getattr(self, "_sound_path_check", None)
        if pending is not None and pending.IsRunning():
            pending.Restart(CUSTOM_PATH_CHECK_DELAY_MS)
        else:
            self._sound_path_check = wx.CallLater(
                CUSTOM_PATH_CHECK_DELAY_MS, self._update_sound_preview_visibility)
        self._mw._schedule_save_settings()

    def _build_group_ui(self, panel, outer):
        """wx.Notebook with three accessible tabs."""
        self._notebook = wx.Notebook(panel)

        # ── Overview tab ─────────────────────────────────────────────────────
        overview_page = wx.Panel(self._notebook)
        ov_sizer = wx.BoxSizer(wx.VERTICAL)
        self._overview_ctrl = wx.TextCtrl(
            overview_page,
            value=self._i18n.t("loading"),
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP,
        )
        ov_sizer.Add(self._overview_ctrl, 1, wx.EXPAND | wx.ALL, 8)
        self._add_profile_picture_button(overview_page, ov_sizer)
        from ui.dialogs.group_invitation_dialog import add_invitation_button
        self._invitation_btn = add_invitation_button(self, overview_page, ov_sizer)
        from ui.dialogs.group_membership_requests import add_membership_requests_button
        self._requests_btn = add_membership_requests_button(self, overview_page, ov_sizer)
        # Show editing only after confirmed membership and edit permission.
        self._edit_name_btn = OptionalButton(
            overview_page, self._mw, "chat_info", "edit_group_name", label=self._i18n.t("edit_group_name"))
        self._edit_name_btn.Hide()
        self._edit_name_btn.Bind(wx.EVT_BUTTON, self._on_edit_group_name)
        ov_sizer.Add(self._edit_name_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._edit_desc_btn = OptionalButton(
            overview_page, self._mw, "chat_info", "edit_group_description", label=self._i18n.t("edit_group_description"))
        self._edit_desc_btn.Hide()
        self._edit_desc_btn.Bind(wx.EVT_BUTTON, self._on_edit_group_description)
        ov_sizer.Add(self._edit_desc_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._add_members_btn_overview = wx.Button(
            overview_page, label=self._i18n.t("group_data_add_member_btn"))
        self._add_members_btn_overview.Disable()
        # Both tabs use the same metadata; the provider checks again on add.
        self._add_members_btn_overview.Bind(wx.EVT_BUTTON, self._on_add_members)
        ov_sizer.Add(self._add_members_btn_overview, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self._build_sound_picker(overview_page, ov_sizer)
        self._build_auto_ai_options(overview_page, ov_sizer)
        self._add_edit_alerts_button(overview_page, ov_sizer)
        overview_page.SetSizer(ov_sizer)
        self._notebook.AddPage(overview_page, self._i18n.t("group_overview_tab"))

        # ── Participants tab ──────────────────────────────────────────────────
        part_page = wx.Panel(self._notebook)
        pt_sizer = wx.BoxSizer(wx.VERTICAL)
        self._part_list = wx.ListCtrl(
            part_page, style=wx.LC_REPORT | wx.LC_SINGLE_SEL
        )
        self._part_list.InsertColumn(0, self._i18n.t("conversations"), width=200)
        self._part_list.InsertColumn(1, self._i18n.t("phone_label"),   width=160)
        self._part_list.InsertColumn(2, self._i18n.t("group_admin"),   width=80)
        self._part_list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self._on_participant_activated)
        self._part_list.Bind(wx.EVT_KEY_DOWN, self._on_part_list_key_down)
        self._part_list.Bind(wx.EVT_CONTEXT_MENU, self._on_participant_context_menu)
        pt_sizer.Add(self._part_list, 1, wx.EXPAND | wx.ALL, 8)
        self._add_members_btn = wx.Button(
            part_page, label=self._i18n.t("group_data_add_member_btn"))
        self._add_members_btn.Disable()   # updated from group permissions
        self._add_members_btn.Bind(wx.EVT_BUTTON, self._on_add_members)
        pt_sizer.Add(self._add_members_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self._add_member_tag_button(part_page, pt_sizer)
        part_page.SetSizer(pt_sizer)
        self._notebook.AddPage(part_page, self._i18n.t("group_participants_tab"))

        self._build_media_tab()
        self._build_starred_tab()

        outer.Add(self._notebook, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

    def _build_media_tab(self):
        """Add the Media tab to self._notebook.

        Shared by groups and one-to-one chats: WhatsApp itself offers media for
        both, and everything this tab does is chat-shaped rather than
        group-shaped — it reads the conversation's own history out of the
        database and drives ConversationsPanel's handlers. Extracted rather
        than duplicated so the two stay identical, which matters more here than
        usual: someone who has learned this tab in a group must find the same
        control order, the same shortcuts and the same announcements in a
        private chat.

        The list comes FIRST and the type checkboxes after it, so the tab opens
        on its content rather than on its controls.
        """
        media_page = wx.Panel(self._notebook)
        md_sizer = wx.BoxSizer(wx.VERTICAL)

        # Same control and shape as the conversation list's own filter, so the
        # two read alike to someone who already knows one of them.
        self._media_filter = GROUP_MEDIA_FILTERS[0]
        self._media_filter_radio = wx.RadioBox(
            media_page,
            label=self._i18n.t("group_media_filter_label"),
            choices=[
                self._i18n.t("group_media_filter_all"),
                self._i18n.t("group_media_filter_downloaded"),
                self._i18n.t("group_media_filter_not_downloaded"),
            ],
            majorDimension=1,
            style=wx.RA_SPECIFY_ROWS,
        )
        self._media_filter_radio.Bind(wx.EVT_RADIOBOX, self._on_media_filter_changed)
        md_sizer.Add(
            self._media_filter_radio, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8
        )

        # How the list is ordered. A plain choice rather than clickable column headers:
        # a header click is awkward with a keyboard and NVDA announces nothing useful.
        self._media_sort = DEFAULT_MEDIA_SORT
        self._media_sort_choice = add_labelled(
            media_page, md_sizer, self._i18n.t("media_sort_label"),
            lambda: TypeAheadChoice(media_page, choices=[
                self._i18n.t(f"media_sort_{order}") for order in MEDIA_SORT_ORDERS]))
        self._media_sort_choice.SetSelection(MEDIA_SORT_ORDERS.index(self._media_sort))
        self._media_sort_choice.Bind(wx.EVT_CHOICE, self._on_media_sort_changed)

        self._media_query = ""
        self._media_search = add_labelled(media_page, md_sizer, self._i18n.t("media_search_submit"),
                                          lambda: wx.TextCtrl(media_page, style=wx.TE_PROCESS_ENTER))
        self._media_search.Bind(wx.EVT_TEXT_ENTER, self._submit_media_search)
        self._media_list_label = wx.StaticText(
            media_page, label=self._i18n.t("group_media_list_label")
        )
        md_sizer.Add(self._media_list_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)

        # Deliberately the same widget and column the conversation's own
        # message list uses, and rows are rendered by that panel's
        # _render_message_line() - a media row has to read identically in both
        # places, and a second renderer here would drift from it silently.
        self._media_list = wx.ListCtrl(
            media_page, style=wx.LC_REPORT | wx.LC_SINGLE_SEL
        )
        # size= above is only the initial size; without a minimum the sizer squeezes
        # the list to a sliver once the controls around it need the room.
        self._media_list.SetMinSize((-1, 110))
        self._media_list.InsertColumn(
            0, self._i18n.t("group_media_list_label").replace("&", ""), width=460
        )
        self._media_list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self._on_media_activated)
        self._media_list.Bind(wx.EVT_CONTEXT_MENU, self._on_media_context_menu)
        self._media_list.Bind(wx.EVT_KEY_DOWN, self._on_media_list_key_down)
        self._media_list.Bind(wx.EVT_LIST_ITEM_FOCUSED, self._on_media_row_focused)
        self._media_list.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_media_row_focused)
        md_sizer.Add(self._media_list, 1, wx.EXPAND | wx.ALL, 8)

        # Open / Save As as real buttons, reachable with Tab straight after the
        # list — the same affordance the conversation panel gives a media
        # message (_action_open_btn / _action_save_as_btn). The context menu
        # alone is not equivalent: it needs a right-click or the menu key, and
        # it does not show up in the Tab order at all.
        media_btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self._media_open_btn = OptionalButton(
            media_page, self._mw, "chat_info", "group_media_open_btn", label=self._i18n.t("group_media_open_btn"))
        self._media_open_btn.Bind(wx.EVT_BUTTON, self._on_media_open_btn)
        media_btn_row.Add(self._media_open_btn, 0, wx.RIGHT, 6)

        self._media_save_btn = OptionalButton(
            media_page, self._mw, "chat_info", "group_media_save_as_btn", label=self._i18n.t("group_media_save_as_btn"))
        # Reports Ctrl+Shift+S to the screen reader, exactly as the panel's own
        # Save-As button does — the shortcut works here too, so it has to be
        # announced here too.
        self._media_save_btn.SetAccessible(AccessibleSaveAs())
        self._media_save_btn.Bind(wx.EVT_BUTTON, self._on_media_save_btn)
        media_btn_row.Add(self._media_save_btn, 0)
        self._media_jump_btn = OptionalButton(
            media_page, self._mw, "chat_info", "media_jump_original", label=self._i18n.t("media_jump_original"))
        self._media_jump_btn.Bind(wx.EVT_BUTTON, self._jump_to_media)
        media_btn_row.Add(self._media_jump_btn, 0, wx.LEFT, 6)
        md_sizer.Add(media_btn_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._media_label = wx.StaticText(
            media_page, label=self._i18n.t("loading")
        )
        md_sizer.Add(self._media_label, 0, wx.LEFT | wx.RIGHT, 8)

        self._media_types_label = wx.StaticText(
            media_page, label=self._i18n.t("group_media_types_label")
        )
        md_sizer.Add(self._media_types_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)

        # Same widget as Settings > Interface do usuario and the reaction
        # picker - see the comment there for why not wx.CheckListBox.
        self._media_types_list = wx.ListCtrl(
            media_page, style=wx.LC_REPORT | wx.LC_SINGLE_SEL, size=(-1, 110)
        )
        self._media_types_list.InsertColumn(
            0, self._i18n.t("group_media_types_label").replace("&", ""), width=460
        )
        self._media_types_list.EnableCheckBoxes(True)
        defaults = self._default_media_types()
        for idx, key in enumerate(GROUP_MEDIA_TYPES):
            self._media_types_list.Append((self._i18n.t(f"group_media_type_{key}"),))
            self._media_types_list.CheckItem(idx, key in defaults)
        # Space does NOT toggle a wx.ListCtrl checkbox on wxMSW — the
        # native control treats it as a selection key and swallows it, so
        # the box only ever moved with Enter. Handled explicitly here.
        self._media_types_list.Bind(wx.EVT_KEY_DOWN, self._on_media_type_key_down)
        self._media_types_list.Bind(
            wx.EVT_LIST_ITEM_ACTIVATED, self._on_media_type_activated
        )
        self._media_types_list.Bind(
            wx.EVT_LIST_ITEM_CHECKED, self._on_media_type_toggled
        )
        self._media_types_list.Bind(
            wx.EVT_LIST_ITEM_UNCHECKED, self._on_media_type_toggled
        )
        self._focus_first(self._media_types_list)
        md_sizer.Add(
            self._media_types_list, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8
        )

        media_page.SetSizer(md_sizer)
        self._notebook.AddPage(media_page, self._i18n.t("group_media_tab"))
        self._media_page_index = self._notebook.GetPageCount() - 1
        self._notebook.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, self._on_notebook_page_changed)
        self._refresh_media_list()

    # ── Data fetch (background thread) ───────────────────────────────────────

    def _fetch_data(self):
        # This runs on a background thread with no caller to report failures
        # to — an uncaught exception here just kills the thread silently (in
        # a compiled windowed build, its traceback goes nowhere), leaving the
        # dialog showing "loading" forever with no way to know why. Wrap the
        # whole thing so a real bug still logs a traceback and still clears
        # the "loading" placeholders instead of leaving them stuck.
        try:
            if self._is_group:
                # Before the group-info round trip: the tab is visible from the
                # moment the dialog opens, and this only touches the local
                # database plus the media folder.
                self._load_media_history()
                data = self._mw.get_group_info(self._jid)
                # Before the rows, which are read when the focus reaches them.
                details = fetch_contact_details(self._mw, self._jid) if data else {}
                if details:
                    data = {**data, "details": details}
                tags = fetch_member_tags(self._mw, self._jid) if data else None
                if tags is not None:
                    data = {**data, "memberTags": tags}
                # Media count needs one os.path.isfile() stat call per media
                # message in the group — computed here, on the background
                # thread, rather than inside _populate_group() (which runs via
                # wx.CallAfter on the main/UI thread). A busy group can have
                # hundreds of media messages, and that loop running
                # synchronously on the UI thread is exactly what froze the
                # window right as the dialog finished loading — reported
                # live as freezing specifically while switching between the
                # dialog's tabs, which is just when a user's input happens to
                # land during that window (issue #52).
                #
                # Posted BEFORE the @lid resolution, never after it. That
                # resolution is sequential and throttled — about 0.6 s per
                # unmapped participant — and it used to run first, so Overview
                # and Participants both sat on "loading" until every last one
                # was done. Measured on a real account: 305 unmapped members in
                # a 368-member group, over three minutes of "loading" with the
                # group-info answer already in hand after 50 ms. Reported as
                # the dialog never loading when the user moved to another tab,
                # which is simply what anyone does while nothing appears.
                wx.CallAfter(self._populate_group, data)
                # Guarded here as well as inside: the rows are already posted,
                # and anything escaping to the handler below would post
                # _populate_group({}) on top of them.
                try:
                    self._resolve_participant_lids(data)
                except Exception:
                    logging.exception(
                        "[ConversationDataDialog] participant @lid resolution failed for %s",
                        self._jid,
                    )
            else:
                # Same order as the group branch: the Media tab is visible from
                # the moment the dialog opens and only touches the local
                # database plus the media folder, so it is filled before the
                # profile round trip rather than behind it.
                self._load_media_history()
                if self._jid.endswith("@lid") and self._jid not in getattr(self._mw, "_lid_to_phone", {}):
                    try:
                        self._mw.resolve_lid_jids_via_api([self._jid])
                    except Exception:
                        pass
                data = self._mw.get_contact_profile(self._jid)
                data["details"] = fetch_contact_details(self._mw, self._jid)
                wx.CallAfter(self._populate_personal, data)
                refresh_dialog_presence(self)
                # After the profile is posted, so a slow answer here never
                # delays the Overview tab. Never raises (it posts its own
                # "unavailable" row), so it cannot disturb the lines above.
                self._load_common_groups()
        except Exception:
            logging.exception("[ConversationDataDialog] _fetch_data failed for %s", self._jid)
            if self._is_group:
                wx.CallAfter(self._populate_group, {})
            else:
                wx.CallAfter(self._populate_personal, {})
                # The common-groups request is the last step of the try block,
                # so an error anywhere above means it never ran: say so rather
                # than leaving that tab on "loading".
                wx.CallAfter(self._populate_common_groups, None)

    def _populate_personal(self, data: dict):
        """Fill the personal-chat TextCtrl (called on main thread)."""
        closed = getattr(self, '_closed', None)
        if closed is not None and closed.is_set():
            return
        # _fetch_data()'s background thread starts in __init__, before the
        # caller has called ShowModal() — a fast local WPPConnect response
        # routinely won this race and got here while IsShown() was still
        # False (ShowModal() hadn't finished entering its modal loop yet),
        # so this used to bail out silently every time, leaving every tab on
        # "loading" forever. The widgets themselves are already built by
        # _build_ui() before the thread ever starts, so there is nothing to
        # wait for here — the only real risk is the dialog having been
        # destroyed (closed) before the data arrived, which self.IsShown()
        # doesn't reliably guard anyway once the wx C++ object is gone.
        try:
            self._populate_personal_unsafe(data)
        except RuntimeError:
            pass  # dialog was closed/destroyed before data arrived
        except Exception:
            # See _populate_group()'s equivalent guard.
            logging.exception("[ConversationDataDialog] _populate_personal failed for %s", self._jid)

    def _populate_personal_unsafe(self, data: dict):
        i18n  = self._i18n
        lines = []
        # The API wraps the contact under "response"; the top-level "status" is
        # the request result ("success"), not profile data — read from response.
        cdata = data.get("response") if isinstance(data.get("response"), dict) else {}
        name  = bot_chat_rename.overview_name(
            self._jid, self._name,
            cdata.get("name") or cdata.get("formattedName") or data.get("name"))

        # Resolve phone number: @lid JIDs are opaque device IDs, not phone
        # numbers — bridge them to the real phone JID via the reverse cache.
        jid = self._jid
        lid_to_phone = getattr(self._mw, "_lid_to_phone", {})
        if jid.endswith("@lid"):
            phone_jid = lid_to_phone.get(jid, "")
            if phone_jid:
                jid = phone_jid
        canonical = jid
        phone = format_number(jid) if not jid.endswith("@lid") else ""

        lines.append(f"{i18n.t('conversations')}: {name}")
        if phone:
            lines.append(f"{i18n.t('phone_label')}: {phone}")

        # Fields the /contact/ reply already carries: the name the person chose
        # for themselves, a business's verified name, and the account type.
        lines.extend(contact_identity_lines(cdata, name, i18n))

        # About/bio text comes from the dedicated profile-status endpoint
        # (exposed as "aboutText"). Never use the top-level "status", which is
        # the API result word ("success").
        about = str(data.get("aboutText") or "").strip()
        if about:
            lines.append(f"{i18n.t('about_label')}: {about}")

        # Username, verified badge and business profile (core/contact_details.py).
        details = data.get("details")
        lines.extend(contact_details_lines(details, i18n))

        # Read the shared snapshot after the profile worker's cache callback.
        # Captured HTTP values must not override later live/withheld information.
        before = list(lines)
        current_presence = presence_line(self._mw, canonical, i18n)
        if current_presence:
            lines.append(current_presence)
        suffix_start = len(lines)

        # Mute and disappearing messages, from what the client already holds
        # (its mute map and the chat-list snapshot); no line when it has none.
        lines.extend(chat_settings_lines(self._mw, self._jid, i18n, _fmt_ts))
        lines.extend(advanced_privacy_lines(details, i18n))
        lines.extend(encryption_lines(self._jid, i18n, (details or {}).get("managedBy")))

        self._info_ctrl.SetValue("\n".join(lines))
        self._info_ctrl.SetFocus()
        track_personal_presence(self, before, lines[suffix_start:], current_presence)

    def _populate_group(self, data: dict):
        """Fill the group Notebook tabs (called on main thread)."""
        # See _populate_personal()'s identical comment: the IsShown() gate
        # this used to have lost a race against _fetch_data()'s background
        # thread on every single group (a local WPPConnect group-info call
        # is fast enough to consistently return before ShowModal() finishes
        # entering its modal loop), so Overview/Participants/Media never
        # populated for ANY group — always stuck on "loading".
        try:
            self._populate_group_unsafe(data)
        except RuntimeError:
            pass  # dialog was closed/destroyed before data arrived
        except Exception:
            # See _fetch_data(): this runs from a wx.CallAfter callback, so an
            # uncaught exception here is swallowed by wx's event loop with no
            # visible trace — the three tabs simply stay on "loading" forever
            # with no clue why. get_group_info()'s real response field names
            # (description/createdAt/isAdmin, no top-level "size") didn't
            # match what this method originally read (desc/creation/admin/
            # size), so real data always kept the Overview tab wrong or
            # (depending on exactly which field access failed) never reached
            # SetValue() at all. Fixed those below, but keep this guard too:
            # any other unexpected shape from the API should log instead of
            # silently hanging the dialog.
            logging.exception("[ConversationDataDialog] _populate_group failed for %s", self._jid)

    # Unmapped @lid participants resolved between repaints of the rows. At
    # ~0.6 s each that is a repaint every ~15 s — often enough that names
    # visibly arrive while the dialog is open, rarely enough that a screen
    # reader sitting on a changed row is not re-reading it constantly.
    _LID_RESOLVE_CHUNK = 25
    # JIDs per resolve_lid_jids_via_api() call. Not one: every call ends by
    # scheduling a full chat-list rebuild, the cost register_jid_mapping()'s
    # defer_ui exists to avoid, and one JID per call would rebuild it every
    # ~0.6 s for minutes. Not a whole chunk either: closing is only noticed
    # between calls, and 25 JIDs is ~15 s of API calls for nobody. Five bounds
    # both at ~3 s. Must divide _LID_RESOLVE_CHUNK.
    _LID_RESOLVE_BATCH = 5

    def _resolve_participant_lids(self, data: dict) -> None:
        """Resolve unmapped @lid participants AFTER the rows are shown.

        Runs on the background fetch thread, _LID_RESOLVE_BATCH JIDs per call
        so that closing the dialog is noticed within a few seconds rather than
        one chunk, and repaints the rows every _LID_RESOLVE_CHUNK lookups plus
        once at the end. Stops when the dialog is closed: the resolution only
        exists to improve this list, and a 300-member group would otherwise
        keep calling the API for minutes on behalf of nobody — the next
        opening picks up wherever this left off, since everything resolved so
        far is already in the mapping caches.

        This loop is the ONLY thing resolving on the dialog's behalf, which is
        why _participant_row() passes resolve_missing=False. With the rows now
        built before resolution, the default would start one unthrottled
        thread per unmapped member — ~305 at once on the reported group — and
        this loop would then skip every one of them as already in flight and
        repaint before any answer came back.

        Owns its own failures. It runs after the rows were posted, and letting
        an exception reach _fetch_data()'s handler would post
        _populate_group({}) on top of a perfectly good list.
        """
        lid_to_phone = getattr(self._mw, "_lid_to_phone", {})
        lids = unresolved_participant_lids(
            (data or {}).get("participants"), lid_to_phone
        )
        chunk = self._LID_RESOLVE_CHUNK
        batch = self._LID_RESOLVE_BATCH
        done = 0
        for start in range(0, len(lids), batch):
            if self._closed.is_set():
                return
            try:
                self._mw.resolve_lid_jids_via_api(lids[start:start + batch])
            except Exception:
                logging.exception(
                    "[ConversationDataDialog] participant @lid resolution failed for %s",
                    self._jid,
                )
                break
            done += len(lids[start:start + batch])
            if done % chunk == 0 and not self._closed.is_set():
                wx.CallAfter(self._refresh_participant_rows)
        # The last partial round — and, after a failure, whatever did resolve.
        # Also picks up a lookup another caller (a presence event, the
        # conversation panel) finished before this point for a JID this loop
        # skipped as already in flight; one finishing later waits for the next
        # opening.
        if done % chunk != 0 and not self._closed.is_set():
            wx.CallAfter(self._refresh_participant_rows)

    def _participant_row(self, p_jid: str, is_admin: bool):
        """(row label, phone column, name, JID to navigate to) for one member.

        Shared by the first fill and by _refresh_participant_rows(), so a row
        repainted after @lid resolution reads exactly as it would have if the
        mapping had been known from the start.
        """
        i18n = self._i18n
        lid_to_phone = getattr(self._mw, "_lid_to_phone", {})
        # Bridge @lid JIDs to phone-number JIDs via the reverse cache for correct phone display
        display_phone_jid = p_jid
        if p_jid.endswith("@lid"):
            phone_jid = lid_to_phone.get(p_jid, "")
            if phone_jid:
                display_phone_jid = phone_jid
        p_phone = format_number(display_phone_jid) if not display_phone_jid.endswith("@lid") else display_phone_jid.rsplit("@", 1)[0]
        # Resolve name: use the robust display name resolution method from MainWindow
        # which checks contacts, chats, presence pushNames, and messages.
        # resolve_missing=False: _resolve_participant_lids() does the resolving,
        # throttled — see its docstring for what the default did here.
        p_name = self._mw._resolve_jid_name(p_jid, resolve_missing=False)
        if not p_name or p_name == p_phone or p_name.isdigit() or p_name.replace("+", "").replace("-", "").replace(" ", "").isdigit():
            p_name = p_phone
        # Append the admin status directly onto the row's own text (not
        # just a separate column) so a screen reader always announces it
        # when arrowing through the list, regardless of whether it's
        # configured to report every column of a report-view ListCtrl.
        row_label = (
            f"{p_name}, {i18n.t('group_admin_suffix')}" if is_admin else p_name
        )
        tag = self._member_tag_clause(p_jid)
        if tag:
            row_label = f"{row_label}, {tag}"
        # Store the best available JID for conversation navigation
        resolved_jid = lid_to_phone.get(p_jid, p_jid) if p_jid.endswith("@lid") else p_jid
        return row_label, p_phone, p_name, resolved_jid

    def _refresh_participant_rows(self) -> None:
        """Rewrite, in place, the rows whose name or phone has since resolved.

        Never rebuilds the list: the user may already be arrowing through it,
        and DeleteAllItems() would throw away their position. Only rows whose
        text actually changed are written — a ListCtrl row's accessible name is
        its text, and NVDA re-reads the focused row whenever that name changes,
        so rewriting unchanged rows would be noise for nothing.
        """
        try:
            if not self:
                return
            lst = self._part_list
            count = min(lst.GetItemCount(), len(self._participant_raw_jids))
            lst.Freeze()
            try:
                for idx in range(count):
                    is_admin = self._participant_is_admin[idx]
                    row_label, p_phone, p_name, resolved_jid = self._participant_row(
                        self._participant_raw_jids[idx], is_admin
                    )
                    self._participant_names[idx] = p_name
                    self._participant_jids[idx] = resolved_jid
                    if lst.GetItemText(idx, 0) != row_label:
                        lst.SetItem(idx, 0, row_label)
                    if lst.GetItemText(idx, 1) != p_phone:
                        lst.SetItem(idx, 1, p_phone)
            finally:
                lst.Thaw()
        except RuntimeError:
            pass  # dialog was closed/destroyed before the resolution finished
        except Exception:
            logging.exception(
                "[ConversationDataDialog] participant row refresh failed for %s", self._jid
            )

    def _populate_group_unsafe(self, data: dict):
        i18n = self._i18n

        # ── Overview ─────────────────────────────────────────────────────────
        subject  = data.get("subject") or self._name
        # get_group_info() (main.py) returns the raw group-info response,
        # whose real field names are "description" and "createdAt" — this
        # used to read "desc"/"creation", which don't exist in that response,
        # so the description and creation date silently never showed.
        desc     = data.get("description") or data.get("desc") or ""
        creation = _fmt_ts(data.get("createdAt") or data.get("creation"), i18n)
        participants_list = data.get("participants") or []
        # The API response has no top-level "size" field at all — it must be
        # derived from the participants list.
        size     = data.get("size") or len(participants_list)

        ov_lines = [
            f"{i18n.t('conversations')}: {subject}",
        ]
        if desc:
            ov_lines.append(f"{i18n.t('about_label')}: {desc}")
        if creation:
            ov_lines.append(f"{i18n.t('created_at').format(date=creation)}")
        ov_lines.append(f"{i18n.t('group_size').format(count=size)}")
        ov_lines.extend(advanced_privacy_lines(data.get("details"), i18n))
        self._overview_ctrl.SetValue("\n".join(ov_lines))
        # Kept for the "edit name/description" dialogs below, pre-filled
        # with whatever is currently set (blank string if the group has no
        # description).
        self._group_subject     = subject
        self._group_description = desc
        # The title was built from the name the chat had when the dialog
        # opened. Renaming the group from the very dialog whose title still
        # says the old name left the two disagreeing for as long as it
        # stayed open — and a screen reader re-reads the title on every
        # focus change, so the stale name is heard again and again. Applied
        # here rather than in _on_edit_group_name() because every refresh
        # lands here, including the one _run_group_edit() fires on a
        # successful save, and the value used is the one the server just
        # confirmed rather than what was typed.
        self._apply_subject_to_title(subject)

        # ── Participants ──────────────────────────────────────────────────────
        self._part_list.DeleteAllItems()
        self._participant_jids = []
        self._participant_names: list = []
        self._participant_is_admin: list = []
        self._participant_is_own: list = []
        self._participant_raw_jids = []
        participants = data.get("participants", [])

        my_phone_digits = participant_digits(getattr(self._mw, "my_jid", ""))
        my_lid_digits   = participant_digits(getattr(self._mw, "my_lid", ""))
        user_is_admin = False
        user_is_member = False
        self._keep_member_tags(data.get("memberTags"))      # before the rows that tell them
        for p in participants:
            if not isinstance(p, dict):
                continue
            p_jid   = p.get("id", "")
            # get_group_info()'s real participant shape is {"id", "isAdmin"}
            # — "admin" doesn't exist on it, so this always read False.
            is_admin_bool = bool(p.get("isAdmin") or p.get("admin"))
            is_me = _participant_is_me(
                p_jid, my_phone_digits, my_lid_digits, self._mw._phone_digits_equivalent
            )
            if is_me:
                user_is_member = True
                user_is_admin = user_is_admin or is_admin_bool
            row_label, p_phone, p_name, resolved_jid = self._participant_row(p_jid, is_admin_bool)
            idx = self._part_list.GetItemCount()
            self._part_list.InsertItem(idx, row_label)
            self._part_list.SetItem(idx, 1, p_phone)
            self._part_list.SetItem(idx, 2, i18n.t("group_admin") if is_admin_bool else "")
            self._participant_jids.append(resolved_jid)
            self._participant_names.append(p_name)
            self._participant_is_admin.append(is_admin_bool)
            self._participant_is_own.append(is_me)
            self._participant_raw_jids.append(p_jid)

        self._user_is_admin = user_is_admin
        self._invitation_btn.Enable(True)
        self._requests_btn.Show(user_is_admin)
        self._user_can_edit_group, can_add = group_permissions(user_is_admin, user_is_member, data)
        self._add_members_btn.Enable(can_add)
        self._add_members_btn_overview.Enable(can_add)
        self._show_member_tag_button(data.get("memberTags"), user_is_member)
        self._edit_name_btn.Show(self._user_can_edit_group)
        self._edit_desc_btn.Show(self._user_can_edit_group)
        self._edit_name_btn.GetParent().Layout()

        # A pre-populated list must never leave focus/selection pointing at
        # nothing — mirrors the conversation list's own convention (see
        # conversations.py's Focus(0)/Select(0) usage).
        if self._part_list.GetItemCount() > 0:
            self._part_list.Focus(0)
            self._part_list.Select(0)


    # ── Media tab ────────────────────────────────────────────────────────────

    def _default_media_types(self) -> list:
        """Which categories start checked, from Settings > Interface do usuario.

        A missing or non-list value means "all" - that is the shipped default,
        and it is also what a settings.json predating this option looks like.
        Reading that as "none" would open the tab empty for every existing
        user. An explicitly empty list is honoured: unchecking everything is a
        choice the user is allowed to make.
        """
        saved = (
            self._mw.settings.get("user_interface", {})
            .get("group_media_default_types")
        )
        if not isinstance(saved, (list, tuple)):
            return list(GROUP_MEDIA_TYPES)
        return [k for k in GROUP_MEDIA_TYPES if k in saved]

    def _checked_media_types(self) -> list:
        return [
            key for idx, key in enumerate(GROUP_MEDIA_TYPES)
            if self._media_types_list.IsItemChecked(idx)
        ]

    def _conversation_panel(self):
        """The panel whose renderer and actions this tab borrows."""
        return getattr(self._mw, "conversations_panel", None)

    def _panel_is_on_this_chat(self) -> bool:
        """True when the conversation panel is open on the chat this dialog is
        describing.

        It is not always: this dialog is also reachable from the conversation
        LIST's context menu, for a chat the user never opened. The two
        index-based actions below run against the panel's own _sorted_messages,
        so with the panel on another chat they would act on that chat instead.
        The list still renders and can be browsed either way.
        """
        panel = self._conversation_panel()
        conv = getattr(panel, "conversation", None) if panel else None
        if not conv:
            return False
        normalize = getattr(self._mw, "_normalize_jid", lambda j: j)
        return normalize(conv.get("remoteJid", "")) == normalize(self._jid)

    def _media_source_records(self) -> list:
        """Every message this tab may show, newest history included.

        Prefers the full history loaded from the database by
        _load_media_history() over self._chat's in-memory records. Those
        records hold roughly one page (navigate_to_conversation replaces them
        with db_fetch_limit()'s slice), so before this the tab was really
        showing "media among the last couple of hundred messages" while
        presenting itself as the group's media — and nothing said so. The
        in-memory copy stays as the fallback for the moment before the
        background load lands, and for a session with no database open.
        """
        history = getattr(self, "_media_history", None)
        if history:
            return history
        return (
            self._chat.get("messages", {})
                      .get("messages", {})
                      .get("records", [])
        )

    def _refresh_media_list(self):
        """Repopulate the list from the checked categories and the filter."""
        panel = self._conversation_panel()
        records = self._media_source_records()
        by_type = filter_group_media(records, self._checked_media_types())
        self._media_messages = filter_group_media_by_download(
            by_type, self._media_filter, getattr(self, "_downloaded_media_ids", ())
        )
        if getattr(self, "_media_query", ""):
            self._media_messages = search_media(self._mw, self._jid, self._media_messages, self._media_query)
        self._media_messages = sort_media_messages(
            self._media_messages, getattr(self, "_media_sort", DEFAULT_MEDIA_SORT))

        # Freeze/Thaw so the screen reader gets one event for the rebuild
        # instead of one per row.
        self._media_list.Freeze()
        try:
            self._media_list.DeleteAllItems()
            total = len(self._media_messages)
            for idx, msg in enumerate(self._media_messages):
                if panel is not None and hasattr(panel, "_render_message_line"):
                    line = panel._render_message_line(
                        msg, index=idx, total=total, standalone=True)
                else:
                    line = msg.get("messageType", "")
                line += self._media_size_suffix(panel, msg)
                self._media_list.Append((line,))
        finally:
            self._media_list.Thaw()

        # Shown, deliberately NOT spoken. An earlier version announced this
        # through speak_output on every refresh, on the theory that a count in
        # a StaticText after the list is unreachable by Tab. In use it was the
        # opposite of helpful: changing a filter is exactly when the screen
        # reader should be reading the LIST, and a spoken count talked over
        # that every single time. The first row being focused below is the
        # feedback that the filter changed.
        status_key = self._media_status_key()
        self._media_label.SetLabel(
            self._i18n.t(status_key) if status_key
            else self._i18n.t("group_media_count_label").format(
                count=len(self._media_messages))
        )

        self._focus_first(self._media_list)
        self._on_media_row_focused(wx.CommandEvent())

    def _media_status_key(self):
        """Loading / empty sentence for the list as it is now, None with rows."""
        return media_status_key(
            getattr(self, "_media_loaded", False), len(self._media_messages),
            getattr(self, "_media_filter", ""), bool(getattr(self, "_media_query", "")))

    def _announce_media_status(self):
        """Speak "loading" or "nothing here" when the list has no rows to read.

        Only for those two cases. A count is deliberately never spoken (see
        _refresh_media_list): with rows, the focused first row is the feedback.
        Without rows there is nothing for the screen reader to read, so the
        reason is said instead.
        """
        key = self._media_status_key()
        if not key:
            return
        text = self._i18n.t(key)
        if is_repeat(getattr(self, "_media_last_spoken", None), text):
            return
        self._media_last_spoken = (text, time.monotonic())
        self._mw.speak_output.output(text)

    def _media_tab_is_shown(self) -> bool:
        index = getattr(self, "_media_page_index", None)
        return index is not None and self._notebook.GetSelection() == index

    def _on_notebook_page_changed(self, event):
        event.Skip()
        if self._media_tab_is_shown():
            self._announce_media_status()

    @staticmethod
    def _media_size_suffix(panel, msg) -> str:
        """", 1,2 mb" for a photo, video or audio whose size is known, else "".

        A document's own line already ends in its size, so it gets nothing added.
        """
        if msg.get("messageType") in ("documentMessage", "document"):
            return ""
        size = media_file_size(msg)
        if size is None or panel is None or not hasattr(panel, "_format_filesize"):
            return ""
        text = panel._format_filesize(size)
        return f", {text}" if text else ""

    def _on_media_sort_changed(self, event):
        idx = self._media_sort_choice.GetSelection()
        if 0 <= idx < len(MEDIA_SORT_ORDERS):
            self._media_sort = MEDIA_SORT_ORDERS[idx]
        self._refresh_media_list()

    @staticmethod
    def _focus_first(list_ctrl):
        """Select and focus row 0, WITHOUT taking keyboard focus.

        Select()/Focus() move the item cursor inside the control; only
        SetFocus() would move the caret into it, and that is deliberately not
        called — the user must keep whatever they were on (the filter radio,
        a checkbox) after a refresh reorders the list under them.

        It matters more here than it looks: with nothing selected, the context
        menu and Enter have no row to act on, and a screen reader reaching the
        list by Tab lands on "no selection" instead of on a message. Same
        convention the participants list above and the conversation list in
        conversations.py already follow.
        """
        if list_ctrl.GetItemCount() > 0:
            list_ctrl.Focus(0)
            list_ctrl.Select(0)

    def _selected_media_message(self):
        idx = self._media_list.GetFirstSelected()
        if 0 <= idx < len(getattr(self, "_media_messages", [])):
            return self._media_messages[idx]
        return None

    def _on_media_type_activated(self, event):
        """Enter toggles the row, matching Space.

        Refreshes directly rather than relying on CheckItem() to emit
        EVT_LIST_ITEM_CHECKED: wx does not document a programmatic CheckItem()
        as raising that event, and if it does not, Enter would tick the box and
        leave the list unchanged - silence, for the one user group that cannot
        see the box tick. _refresh_media_list() is idempotent and cheap, so the
        duplicate call when the event DOES fire costs nothing.
        """
        idx = event.GetIndex()
        if 0 <= idx < self._media_types_list.GetItemCount():
            self._media_types_list.CheckItem(
                idx, not self._media_types_list.IsItemChecked(idx)
            )
            self._refresh_media_list()
            self._announce_media_status()

    def _on_media_type_key_down(self, event):
        """Space toggles the focused checkbox, matching Enter."""
        if event.GetKeyCode() != wx.WXK_SPACE:
            event.Skip()
            return
        lst = event.GetEventObject()
        idx = lst.GetFocusedItem()
        if idx is not None and 0 <= idx < lst.GetItemCount():
            lst.CheckItem(idx, not lst.IsItemChecked(idx))
            self._refresh_media_list()
            self._announce_media_status()

    def _on_media_type_toggled(self, event):
        event.Skip()
        self._refresh_media_list()
        self._announce_media_status()

    def _on_media_filter_changed(self, event):
        idx = self._media_filter_radio.GetSelection()
        if 0 <= idx < len(GROUP_MEDIA_FILTERS):
            self._media_filter = GROUP_MEDIA_FILTERS[idx]
        self._refresh_media_list()
        self._announce_media_status()

    def _load_media_history(self):
        """Read the group's whole message history, and which media is on disk.

        Runs on the background fetch thread: both halves are I/O. The database
        read is the point of the method, and the per-message os.path.isfile()
        that answers "baixada / nao baixada" is exactly the loop that froze
        this dialog when it lived on the UI thread (issue #52) — it is done
        once here, into a set, so changing the filter afterwards is pure
        membership testing.
        """
        db = getattr(self._mw, "db", None)
        if db is None:
            wx.CallAfter(self._on_media_history_loaded)
            return
        try:
            queued = pending_snapshot(self._mw)
            history = hide_pending_deletes(
                queued, self._jid, load_media_records(db, self._jid))
        except Exception:
            logging.exception("[conversation_data] media history load failed")
            # Settled, not loading: the tab falls back to the in-memory records.
            wx.CallAfter(self._on_media_history_loaded)
            return
        self._media_history = list(history or [])
        self._downloaded_media_ids = self._scan_downloaded_media(history)
        wx.CallAfter(self._on_media_history_loaded)

    @staticmethod
    def _scan_downloaded_media(records) -> set:
        """The media_cache_id()s in *records* whose bytes are already on disk.

        Both cache locations count. A voice/audio message is written to
        voice_messages/<id>.msv (main.save_audio_locally, and the recorder for
        our own sends), everything else to media/<id>.wzmedia — checking only
        the latter, as this did, reported every audio the user had already
        played inside the app as "nao baixada". The candidate names come from
        ui.conversations' own local_media_cache_paths() rather than a third
        copy of them, so this cannot disagree with the code that wrote the
        file.
        """
        voice_dir = data_path("voice_messages")
        media_dir = data_path("media")
        downloaded = set()
        for msg in records or []:
            cache_id = media_cache_id(msg)
            if not cache_id:
                continue
            if any(os.path.isfile(path) for path
                   in local_media_cache_paths(voice_dir, media_dir, cache_id)):
                downloaded.add(cache_id)
        return downloaded

    def _on_media_history_loaded(self):
        """Back on the UI thread: redraw with the full history."""
        if not self:            # dialog already destroyed
            return
        self._media_loaded = True
        try:
            self._refresh_media_list()
            # Only when the person is looking at the tab: otherwise a finished
            # load would talk over whatever tab they moved on to.
            if self._media_tab_is_shown():
                self._announce_media_status()
        except Exception:
            logging.exception("[conversation_data] media refresh after load failed")

    # ── Driving the message list's own actions ───────────────────────────────
    #
    # Every action here runs ConversationsPanel's own handler rather than a
    # copy: a media row must behave exactly like the same row in the
    # conversation, and a second implementation would drift from it silently.
    #
    # Most of those handlers take a msg dict and never look at the list
    # selection, so they are simply called. Only _on_action_open (which takes
    # an explicit index) and _on_action_save_as (which reads the selection
    # itself) need more, and only those two need the panel to be on this chat.

    def _panel_index_for(self, msg) -> int:
        """Where *msg* sits in the panel's _sorted_messages, or -1.

        Identity first: for the same chat these are the same dict objects the
        panel holds. The key.id fallback covers a list rebuilt (page load,
        populate_messages) between this dialog opening and the action running.
        """
        panel = self._conversation_panel()
        sorted_messages = getattr(panel, "_sorted_messages", None) or []
        for idx, candidate in enumerate(sorted_messages):
            if candidate is msg:
                return idx
        msg_id = (msg.get("key") or {}).get("id", "")
        if not msg_id:
            return -1
        for idx, candidate in enumerate(sorted_messages):
            if isinstance(candidate, dict) and (
                    candidate.get("key") or {}).get("id", "") == msg_id:
                return idx
        return -1

    def _invoke(self, call):
        """Run a panel action, logging a failure instead of dying silently.

        These handlers were written to run from inside the panel; called from a
        modal dialog an unexpected exception would otherwise vanish with no
        trace and read as "the menu item does nothing".
        """
        try:
            call()
        except Exception:
            logging.exception("[conversation_data] media action failed")

    def _invoke_with_index(self, msg, call):
        """For a handler taking an explicit index. No selection is touched.

        Skipping is the right call — applying the action to whatever row that
        index happens to hold would act on the wrong message — but it must not
        be silent. This tab lists the whole history while the panel keeps
        roughly the last 200 messages, so "not in the list" is the ordinary
        case for an older row, and a keypress that produces no sound, no
        announcement and no visible change reads as the app being broken.
        Reported exactly that way. Prefer a message-based handler (see
        ConversationsPanel.activate_message / open_media_message) over this
        whenever one exists.
        """
        index = self._panel_index_for(msg)
        if index < 0:
            logging.info(
                "[conversation_data] media message is no longer in the panel's "
                "list — action skipped rather than applied to another row"
            )
            mw = self._mw
            mw.output(mw.i18n.t("media_action_needs_open_conversation"),
                      interrupt=True)
            return
        self._invoke(lambda: call(index))

    def _submit_media_search(self, event):
        self._media_query = self._media_search.GetValue().strip()
        self._refresh_media_list()
        if self._media_messages:
            self._media_list.SetFocus()
        else:
            self._announce_media_status()

    def _jump_to_media(self, event):
        message = self._selected_media_message()
        if message and (message.get("key") or {}).get("id"):
            self.starred_choice = StarredEntry(self._jid, message, "")
            self.EndModal(wx.ID_OK)

    def _on_media_activated(self, event):
        """Enter on a media row does what Enter does in the message list, with
        one deliberate difference for photos and videos.

        _do_activate_message() routes those to the panel's in-place player when
        Configuracoes > "usar o visualizador" is off — and that player draws
        into a StaticBitmap inside the conversation panel, which is behind this
        modal dialog and disabled. The video would play with its audio audible,
        its frames invisible, and its seek/pause controls unreachable: the only
        way out would be closing the dialog. So this path always uses
        MediaViewerDialog, which is a window of its own and stacks on top
        properly. Everything else (documents, voice messages, stickers) is
        unaffected and goes through the panel's own dispatch.
        """
        if getattr(self, "_media_query", ""):
            self._jump_to_media(event)
            return
        msg = self._selected_media_message()
        panel = self._conversation_panel()
        if msg is None or panel is None or not self._panel_is_on_this_chat():
            return
        msg_type = msg.get("messageType", "")
        # A video set to be transcribed by Enter is, here too: the viewer
        # branch below ran first and played it whatever the setting said.
        if msg_type in ("imageMessage", "videoMessage") and not enter_transcribes(
                panel, msg) and hasattr(panel, "open_media_viewer_for_message"):
            self._invoke(lambda: panel.open_media_viewer_for_message(msg))
            return
        # By message, never by row index. This tab lists the conversation's
        # whole history out of the database while the panel keeps roughly the
        # last 200 messages in memory, so an index lookup returned -1 for most
        # rows and _invoke_with_index() skipped the action without a sound, an
        # announcement or a visible change. Reported as "some audios in the
        # Media tab just do not play" — they were never reaching playback.
        self._invoke(lambda: panel.activate_message(msg))

    def _on_media_row_focused(self, event):
        """Show the action buttons only for a row they can act on.

        A link has no file to open or save, so the buttons would be dead
        controls in the Tab order — worse than absent for someone moving
        through the dialog by keyboard. Same reason the conversation panel
        hides them for a text message.
        """
        event.Skip()
        msg = self._selected_media_message()
        actionable = bool(msg) and group_media_category(msg) != "links" \
            and self._panel_is_on_this_chat()
        jump = getattr(self, "_media_jump_btn", None)
        if jump is not None:
            jump.Enable(bool(msg))
        for btn in (getattr(self, "_media_open_btn", None),
                    getattr(self, "_media_save_btn", None)):
            if btn is not None:
                btn.Enable(actionable)

    def _on_media_open_btn(self, event):
        msg = self._selected_media_message()
        panel = self._conversation_panel()
        if msg is None or panel is None or not self._panel_is_on_this_chat():
            return
        self._invoke(lambda: panel.open_media_message(msg))

    def _on_media_save_btn(self, event):
        msg = self._selected_media_message()
        panel = self._conversation_panel()
        if msg is None or panel is None or not self._panel_is_on_this_chat():
            return
        self._invoke(lambda: panel.save_media_message(msg, parent=self))

    def _delete_selected_media(self):
        """Delete the selected row through the panel's own delete flow.

        Refreshes only when the message actually went: the scope dialog can be
        cancelled, and a refresh then would pointlessly rebuild the list and
        throw the user's place in it away.

        The DB snapshot this tab reads (_media_history) has no idea a message
        was deleted, so the deleted id is dropped from it by hand — otherwise
        the row would come straight back on the next filter change, which
        reads as "the delete did not work".
        """
        msg = self._selected_media_message()
        panel = self._conversation_panel()
        if msg is None or panel is None or not self._panel_is_on_this_chat():
            return
        msg_id = (msg.get("key") or {}).get("id", "")

        def _still_listed():
            return any(
                isinstance(m, dict) and (m.get("key") or {}).get("id", "") == msg_id
                for m in (getattr(panel, "_sorted_messages", None) or [])
            )

        was_listed = _still_listed()
        self._invoke_with_index(
            msg, lambda idx: panel._on_menu_delete_message(idx))
        if not was_listed or _still_listed():
            return          # cancelled, or nothing to do

        history = getattr(self, "_media_history", None)
        if history is not None:
            self._media_history = [
                m for m in history
                if (m.get("key") or {}).get("id", "") != msg_id
            ]
        self._refresh_media_list()

    def _on_media_list_key_down(self, event):
        """Make the shortcuts the context menu advertises actually work here.

        The conversation panel reaches these through an accelerator table on
        the panel itself, which this dialog is not part of — so the same keys
        did nothing on this list while the menu happily displayed them. Handled
        on the list rather than through a dialog-wide accelerator table so they
        cannot fire while the user is on the filter radio or a checkbox.
        """
        event = command_key_event(self, 'messages', event)
        code = event.GetKeyCode()
        ctrl, shift, alt = event.ControlDown(), event.ShiftDown(), event.AltDown()
        msg = self._selected_media_message()
        panel = self._conversation_panel()
        if msg is None or panel is None or not self._panel_is_on_this_chat():
            event.Skip()
            return

        if code == wx.WXK_DELETE and not (ctrl or shift or alt):
            self._delete_selected_media()
            return

        key = chr(code) if 32 < code < 127 else ""
        method = None
        if ctrl and shift and key == "S":
            self._invoke(lambda: panel.save_media_message(msg, parent=self))
            return
        elif alt and shift and key == "D":
            method = "_on_menu_message_data"
        elif ctrl and shift and key == "E":
            method = "_on_menu_forward"
        elif ctrl and shift and key == "R":
            method = "_on_menu_react"
        elif ctrl and shift and key == "O":
            method = "_on_menu_star"
        elif ctrl and not shift and not alt and key == "C":
            method = copy_method_for_message(msg)
        elif alt and not ctrl and not shift and key == "R":
            method = "_on_menu_reply"

        if method is None or not hasattr(panel, method):
            event.Skip()
            return
        self._invoke(lambda m=method: getattr(panel, m)(msg))

    def _on_media_context_menu(self, event):
        """The message list's own actions, on the selected media row."""
        msg = self._selected_media_message()
        panel = self._conversation_panel()
        if msg is None or panel is None:
            return
        i18n = self._i18n
        menu = wx.Menu()
        on_this_chat = self._panel_is_on_this_chat()
        added_any = [False]

        def _add_msg_action(label, method_name):
            """A handler taking (msg) — no selection involved, so it is safe
            whatever chat the panel happens to be on."""
            if not hasattr(panel, method_name):
                return
            item = menu.Append(wx.ID_ANY, label)
            self.Bind(
                wx.EVT_MENU,
                lambda _e, m=method_name: self._invoke(
                    lambda: getattr(panel, m)(msg)),
                item,
            )
            added_any[0] = True

        def _separator():
            if added_any[0]:
                menu.AppendSeparator()
                added_any[0] = False

        # Open: _on_action_open takes an explicit index, so it needs the index
        # but NOT the selection.
        if hasattr(panel, "open_media_message") and on_this_chat:
            open_item = menu.Append(wx.ID_ANY, i18n.t("open"))
            self.Bind(
                wx.EVT_MENU,
                lambda _e: self._invoke(lambda: panel.open_media_message(msg)),
                open_item,
            )
            added_any[0] = True

        # Save as: the one handler that reads the list selection itself.
        if hasattr(panel, "save_media_message") and on_this_chat:
            # save_media_message() carries no bulk-selection branch, so this no
            # longer has to be withheld while the conversation has messages
            # multi-selected: asking to save THIS row saves this row.
            save_item = menu.Append(
                wx.ID_ANY, f"{i18n.t('save_as')}	Ctrl+S")
            self.Bind(
                wx.EVT_MENU,
                lambda _e: self._invoke(lambda: panel.save_media_message(msg, parent=self)),
                save_item,
            )
            added_any[0] = True

        _separator()
        # Labels carry the same accelerator text the conversation's own menu
        # shows, and the keys themselves work on this list too (see
        # _on_media_list_key_down) — a menu that advertises a shortcut which
        # does nothing is worse than one that advertises none.
        for label_key, shortcut, method in _MEDIA_MENU_ACTIONS:
            if label_key == "star_message":
                # Mirrors the panel's own label, which flips with the state.
                label_key = "unstar_message" if msg.get("starred") else "star_message"
            if label_key == "copy_message_text":
                # Same choice as Ctrl+C: a file copies the file, not text.
                method = copy_method_for_message(msg)
                label_key = ("copy_file" if method == "_on_menu_copy_file"
                             else label_key)
            _add_msg_action(f"{i18n.t(label_key)}\t{shortcut}", method)
            if label_key == "react_to_message":
                _separator()

        # Delete is index-based like Open, and unlike the rest it is offered
        # here on purpose: browsing a group's media is exactly when someone
        # finds the thing they want gone. The panel's own handler is used, so
        # the scope dialog (for me / for everyone) and every rule behind it —
        # no "for everyone" on a system event or in the self-chat, the group
        # admin path — behave identically to deleting from the conversation.
        if hasattr(panel, "_on_menu_delete_message") and on_this_chat:
            _separator()
            del_item = menu.Append(
                wx.ID_ANY, f"{i18n.t('delete_message')}\tDelete")
            self.Bind(wx.EVT_MENU, lambda _e: self._delete_selected_media(), del_item)

        if not on_this_chat:
            _separator()
            hint = menu.Append(
                wx.ID_ANY, i18n.t("group_media_actions_need_open_chat")
            )
            hint.Enable(False)

        refresh_popup_shortcuts(self, 'messages', menu)
        self._media_list.PopupMenu(menu)
        menu.Destroy()

    # ── Action handlers ───────────────────────────────────────────────────────

    def _on_add_members(self, event):
        """Open AddMemberDialog to pick contacts to add to this group."""
        from ui.dialogs.add_member_dialog import AddMemberDialog
        dlg = AddMemberDialog(self._mw, self._jid)
        dlg.ShowModal()
        dlg.Destroy()

    def _resolve_contact_phone_jid(self) -> str:
        """This chat's JID resolved to its phone form, even when the chat
        itself is indexed by @lid — main_window.contacts (and the contacts
        table) is keyed by phone JID, not @lid."""
        jid = self._jid
        lid_to_phone = getattr(self._mw, "_lid_to_phone", {})
        if jid.endswith("@lid") and jid in lid_to_phone:
            jid = lid_to_phone[jid]
        return jid

    def _local_contact_entry(self) -> dict | None:
        """The locally-added contact record (NewContactDialog, isSaved=True)
        for this chat's number, or None if there isn't one yet."""
        contact = self._mw.contacts.get(self._resolve_contact_phone_jid())
        if contact and contact.get("isSaved"):
            return contact
        return None

    def _contact_entry(self) -> dict | None:
        """The contact this dialog edits or deletes: a local one, or a number
        already saved in the phone's address book (added through the synced tab
        or on the phone itself). None when there is neither."""
        local = self._local_contact_entry()
        if local is not None:
            return local
        contact = phone_contacts.existing_contact(
            self._mw, self._resolve_contact_phone_jid())
        return contact if phone_contacts.is_phone_synced(contact) else None

    def _populate_contact_action_buttons(self):
        """(Re)build the Add/Edit/Delete contact button(s) for the current
        state — called on dialog build and again after any action that adds,
        edits, or removes the contact for this number (a local one, or one in
        the phone's address book: _contact_entry()), so the buttons switch
        immediately without closing/reopening the dialog.
        """
        sizer = self._contact_action_sizer
        sizer.Clear(delete_windows=True)
        panel = self._contact_panel
        i18n  = self._i18n

        if bot_chat_rename.can_rename(self._jid):
            rename_btn = wx.Button(panel, label=i18n.t("rename_chat"))
            rename_btn.Bind(wx.EVT_BUTTON, self._on_rename_bot_chat)
            sizer.Add(rename_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        elif self._contact_entry() is not None:
            edit_btn = wx.Button(panel, label=i18n.t("edit_contact_local"))
            edit_btn.Bind(wx.EVT_BUTTON, self._on_edit_contact)
            sizer.Add(edit_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

            delete_btn = wx.Button(panel, label=i18n.t("delete_contact_local"))
            delete_btn.Bind(wx.EVT_BUTTON, self._on_delete_contact)
            sizer.Add(delete_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        else:
            add_btn = wx.Button(panel, label=i18n.t("add_contact"))
            add_btn.Bind(wx.EVT_BUTTON, self._on_add_contact)
            sizer.Add(add_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        panel.Layout()

    def _on_rename_bot_chat(self, event):
        """A bot chat takes only a name: no phone, nothing to sync."""
        if not ask_bot_chat_name(self, self._mw, self._jid, self._name):
            return
        self._name = self._mw.chat_display_name(self._jid)
        self.SetTitle(self._dialog_title(self._name))
        threading.Thread(target=self._fetch_data, daemon=True, name="conversation_data_dialog-fetch_data").start()

    def _on_add_contact(self, event):
        """Open NewContactDialog pre-filled with phone and name from this chat."""
        from ui.dialogs.new_contact import NewContactDialog
        # Split the display name into first / surname for the dialog fields.
        parts   = self._name.split(None, 1) if self._name else []
        p_name  = parts[0] if parts else ""
        p_sur   = parts[1] if len(parts) > 1 else ""
        jid = self._resolve_contact_phone_jid()
        dlg = NewContactDialog(
            self._mw, self,
            prefill_phone="" if jid.endswith("@lid") else format_number(jid),
            prefill_name=p_name,
            prefill_surname=p_sur,
            # Still an @lid when no phone number is known for this chat: the
            # dialog then saves under it instead of asking for a number.
            contact_jid=jid,
        )
        result = dlg.ShowModal()
        dlg.Destroy()
        if result == wx.ID_OK:
            self._populate_contact_action_buttons()
            # Refresh the info panel so the new name is visible.
            threading.Thread(target=self._fetch_data, daemon=True, name="conversation_data_dialog-fetch_data").start()

    def _on_edit_contact(self, event):
        """Open NewContactDialog pre-filled with the existing local contact's
        own stored name/surname/phone (not this chat's resolved display
        name, which can differ once the contact has been edited)."""
        from ui.dialogs.new_contact import MODE_LOCAL, MODE_PHONE, NewContactDialog
        contact = self._contact_entry() or {}
        stored_name = (contact.get("name") or self._name or "").strip()
        parts  = stored_name.split(None, 1) if stored_name else []
        p_name = parts[0] if parts else ""
        p_sur  = parts[1] if len(parts) > 1 else ""
        jid = self._resolve_contact_phone_jid()
        # A contact saved to the phone is edited as one (a "local" copy of it
        # would leave the WhatsApp one behind); a local one may become synced.
        synced = phone_contacts.is_phone_synced(contact)
        dlg = NewContactDialog(
            self._mw, self,
            prefill_phone="" if jid.endswith("@lid") else format_number(jid),
            prefill_name=p_name,
            prefill_surname=p_sur,
            initial_mode=MODE_PHONE if synced else MODE_LOCAL,
            modes=(MODE_PHONE,) if synced else (MODE_LOCAL, MODE_PHONE),
            contact_jid=jid,
        )
        dlg.SetTitle(self._i18n.t("edit_contact_local").replace("&", ""))
        result = dlg.ShowModal()
        dlg.Destroy()
        if result == wx.ID_OK:
            self._populate_contact_action_buttons()
            threading.Thread(target=self._fetch_data, daemon=True, name="conversation_data_dialog-fetch_data").start()

    def _on_delete_contact(self, event):
        """Remove the contact entry for this number (confirmation first — this
        can't be undone from here). A contact saved to the phone is removed
        from WhatsApp and the phone too, and kept here if that fails
        (ui/dialogs/contact_removal.py, shared with the Contacts panel)."""
        if getattr(self, "_deleting_contact", False):
            return      # the request of an earlier press is still running
        entry = self._contact_entry()
        # The key the record is really stored under: the tolerant lookup finds
        # it under the other 8/9-digit form of this chat's JID too, and
        # deleting "this chat's JID" would then leave the record behind.
        jid = phone_contacts.key_of(self._mw, entry, self._resolve_contact_phone_jid())
        delete_contact_with_confirmation(
            self._mw, self, self._i18n, entry, jid, self._name, self._finish_delete_contact,
            lambda busy: setattr(self, "_deleting_contact", busy))

    def _finish_delete_contact(self, jid: str):
        self._mw.remove_local_contact(jid)
        if self:
            self._populate_contact_action_buttons()
            threading.Thread(target=self._fetch_data, daemon=True, name="conversation_data_dialog-fetch_data").start()

    def _on_add_to_group(self, event):
        """Open SelectGroupDialog to pick a group to add this contact to."""
        from ui.dialogs.add_member_dialog import SelectGroupDialog
        dlg = SelectGroupDialog(self._mw, self._jid, self._name)
        dlg.ShowModal()
        dlg.Destroy()

    def _on_participant_activated(self, event):
        """Enter / double-click on a participant row: open a private conversation."""
        idx = event.GetIndex()
        if idx < 0 or idx >= len(self._participant_jids):
            return
        jid = self._participant_jids[idx]
        # Skip groups and @lid participants that could not be resolved to a phone.
        if not jid or jid.endswith("@g.us") or jid.endswith("@lid"):
            return
        # Schedule navigation after the dialog closes so the main window is
        # the active window when navigate_to_conversation_jid runs. The name
        # labels a conversation it has to create for someone never talked to.
        names = getattr(self, "_participant_names", None) or []
        name = names[idx] if idx < len(names) else ""
        wx.CallAfter(self._mw.navigate_to_conversation_jid, jid, name)
        self.EndModal(wx.ID_CANCEL)

    def _on_part_list_key_down(self, event):
        """Space on the participants list also activates the item (like Enter)."""
        kc = event.GetKeyCode()
        if kc == wx.WXK_SPACE:
            idx = self._part_list.GetFocusedItem()
            if idx >= 0:
                self._part_list.Select(idx)
                class _E:
                    def GetIndex(self): return idx
                self._on_participant_activated(_E())
        else:
            event.Skip()

    # ── Participant context menu (admin-only actions) ──────────────────────────

    def _on_participant_context_menu(self, event):
        """Right-click / Menu key / Shift+F10 on a participant row.

        Remove/promote/demote are admin-only server-side actions — the menu
        items are left out entirely (not just disabled) when the current
        user isn't a group admin, rather than showing options that would
        just fail. The user's own row offers their member tag, admin or not.
        """
        idx = self._part_list.GetFirstSelected()
        if idx < 0:
            idx = self._part_list.GetFocusedItem()
        if idx < 0 or idx >= len(self._participant_jids):
            return
        jid       = self._participant_jids[idx]
        name      = self._participant_names[idx] if idx < len(self._participant_names) else jid
        is_admin  = self._participant_is_admin[idx] if idx < len(self._participant_is_admin) else False

        menu = wx.Menu()
        self._append_member_tag_item(menu, idx < len(self._participant_is_own) and self._participant_is_own[idx])
        if self._user_is_admin:
            self._append_admin_items(menu, jid, name, is_admin)
        if menu.GetMenuItemCount():
            refresh_popup_shortcuts(self, 'messages', menu)
            self.PopupMenu(menu)
        menu.Destroy()

    def _append_admin_items(self, menu, jid, name, is_admin):
        i18n = self._i18n
        remove_item = menu.Append(wx.ID_ANY, i18n.t("remove_member"))
        self.Bind(wx.EVT_MENU, lambda e, j=jid, n=name: self._on_remove_member(j, n), remove_item)

        if is_admin:
            demote_item = menu.Append(wx.ID_ANY, i18n.t("demote_from_admin"))
            self.Bind(wx.EVT_MENU, lambda e, j=jid, n=name: self._on_demote_member(j, n), demote_item)
        else:
            promote_item = menu.Append(wx.ID_ANY, i18n.t("promote_to_admin"))
            self.Bind(wx.EVT_MENU, lambda e, j=jid, n=name: self._on_promote_member(j, n), promote_item)

    def _show_group_action_error(self, message: str):
        wx.MessageBox(
            message,
            self._i18n.t("error").format(app_name=self._mw.app_name),
            wx.OK | wx.ICON_ERROR,
            self,
        )

    def _run_group_participant_action(self, api_fn, jid: str, name: str, fail_key: str):
        """Call a remove/promote/demote API method on a background thread
        and refresh the participants tab on success, or surface the error
        on failure — including a genuine permission rejection from the
        server (the client-side is-admin check above is only a best-effort
        guard against showing options that can't work; the server is the
        real authority)."""
        ok, err = api_fn(self._jid, [jid])

        def _done():
            if ok:
                threading.Thread(target=self._fetch_data, daemon=True, name="conversation_data_dialog-fetch_data").start()
            else:
                self._show_group_action_error(
                    self._i18n.t(fail_key).format(name=name, error=err or "?")
                )
        wx.CallAfter(_done)

    def _on_remove_member(self, jid: str, name: str):
        if not self._user_is_admin:
            self._show_group_action_error(self._i18n.t("group_action_no_permission"))
            return
        i18n = self._i18n
        confirmed = wx.MessageBox(
            i18n.t("remove_member_confirm").format(name=name),
            i18n.t("remove_member"),
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        if confirmed != wx.YES:
            return
        threading.Thread(
            target=self._run_group_participant_action,
            args=(self._mw.remove_group_members, jid, name, "remove_member_failed"),
            daemon=True, name="conversation_data_dialog-run_group_participant_action",
        ).start()

    def _on_promote_member(self, jid: str, name: str):
        if not self._user_is_admin:
            self._show_group_action_error(self._i18n.t("group_action_no_permission"))
            return
        i18n = self._i18n
        confirmed = wx.MessageBox(
            i18n.t("promote_confirm").format(name=name),
            i18n.t("promote_to_admin"),
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        if confirmed != wx.YES:
            return
        threading.Thread(
            target=self._run_group_participant_action,
            args=(self._mw.promote_group_members, jid, name, "promote_failed"),
            daemon=True, name="conversation_data_dialog-run_group_participant_action",
        ).start()

    def _on_demote_member(self, jid: str, name: str):
        if not self._user_is_admin:
            self._show_group_action_error(self._i18n.t("group_action_no_permission"))
            return
        i18n = self._i18n
        confirmed = wx.MessageBox(
            i18n.t("demote_confirm").format(name=name),
            i18n.t("demote_from_admin"),
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        if confirmed != wx.YES:
            return
        threading.Thread(
            target=self._run_group_participant_action,
            args=(self._mw.demote_group_members, jid, name, "demote_failed"),
            daemon=True, name="conversation_data_dialog-run_group_participant_action",
        ).start()

    # ── Admin-only group name/description editing ───────────────────────────────

    def _prompt_text_edit(self, title: str, label: str, initial: str, multiline: bool = False):
        """Small Save/Cancel dialog pre-filled with *initial*. Returns the
        new text on Save, or None on Cancel/close."""
        dlg = wx.Dialog(self, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        sizer = wx.BoxSizer(wx.VERTICAL)

        lbl = wx.StaticText(dlg, label=label)
        sizer.Add(lbl, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)

        style = wx.TE_MULTILINE if multiline else 0
        field = wx.TextCtrl(dlg, value=initial or "", style=style)
        sizer.Add(field, 1 if multiline else 0, wx.EXPAND | wx.ALL, 8)

        btn_sizer = wx.StdDialogButtonSizer()
        save_btn = wx.Button(dlg, wx.ID_OK, label=self._i18n.t("save_btn"))
        cancel_btn = wx.Button(dlg, wx.ID_CANCEL, label=self._i18n.t("cancel"))
        btn_sizer.AddButton(save_btn)
        btn_sizer.AddButton(cancel_btn)
        btn_sizer.Realize()
        sizer.Add(btn_sizer, 0, wx.ALIGN_RIGHT | wx.ALL, 8)

        dlg.SetSizer(sizer)
        dlg.SetSize((420, 260 if multiline else 150))
        save_btn.SetDefault()
        field.SetFocus()
        field.SetInsertionPointEnd()

        result = dlg.ShowModal()
        value = field.GetValue() if result == wx.ID_OK else None
        dlg.Destroy()
        return value

    def _run_group_edit(self, api_fn, new_value: str, fail_key: str):
        ok, err = api_fn(self._jid, new_value)

        def _done():
            if ok:
                threading.Thread(target=self._fetch_data, daemon=True, name="conversation_data_dialog-fetch_data").start()
            else:
                self._show_group_action_error(self._i18n.t(fail_key).format(error=err or "?"))
        wx.CallAfter(_done)

    def _on_edit_group_name(self, event):
        if not getattr(self, "_user_can_edit_group", False):
            self._show_group_action_error(self._i18n.t("group_action_no_permission"))
            return
        new_name = self._prompt_text_edit(
            # The button's label, minus its mnemonic marker: a title would
            # show the "&" as text.
            split_mnemonic(self._i18n.t("edit_group_name"))[0],
            self._i18n.t("group_name_label"),
            self._group_subject,
        )
        if new_name is None:
            return
        new_name = new_name.strip()
        if not new_name or new_name == (self._group_subject or ""):
            return
        threading.Thread(
            target=self._run_group_edit,
            args=(self._mw.set_group_subject, new_name, "edit_group_name_failed"),
            daemon=True, name="conversation_data_dialog-run_group_edit",
        ).start()

    def _on_edit_group_description(self, event):
        if not getattr(self, "_user_can_edit_group", False):
            self._show_group_action_error(self._i18n.t("group_action_no_permission"))
            return
        new_desc = self._prompt_text_edit(
            split_mnemonic(self._i18n.t("edit_group_description"))[0],
            self._i18n.t("group_description_label"),
            self._group_description,
            multiline=True,
        )
        if new_desc is None:
            return
        new_desc = new_desc.strip()
        if new_desc == (self._group_description or "").strip():
            return
        threading.Thread(
            target=self._run_group_edit,
            args=(self._mw.set_group_description, new_desc, "edit_group_description_failed"),
            daemon=True, name="conversation_data_dialog-run_group_edit",
        ).start()
