import ctypes
import os
import sys
import wx
from core.chat_row_text import AFTER as UNREAD_AFTER, BEFORE as UNREAD_BEFORE
from core.link_preview_reading import (
    STYLE_LABEL_KEYS as LINK_PREVIEW_STYLE_LABEL_KEYS,
    style_at as link_preview_style_at,
    style_index as link_preview_style_index,
)
from core.page_size import MAX_MESSAGES_PAGE_SIZE, clamp_messages_page_size
from ui.dialogs.numeric_fields import (
    BACKUP_HOURS_MAXIMUM, MEDIA_DAYS_RANGE, MEDIA_MB_RANGE, PAGE_JUMP_MAXIMUM, PORT_RANGE,
    make_number_field, read_number, settle_text)

from ui.dialogs.typing_feedback_controls import TypingFeedbackControls
from ui.dialogs.sound_event_files import SoundEventFiles
from ui.dialogs.shortcut_capture import clears_hotkey
from wx.lib.scrolledpanel import ScrolledPanel
from core import connection_engine as engines
from main_window.close_action import CLOSE_ACTIONS, resolve_close_action
from core.listed_chats import channels_listed
from core.away_mode import (
    DEFAULT_MINUTES as AWAY_DEFAULT_MINUTES, ENABLED_KEY as AWAY_ENABLED_KEY,
    MAX_MINUTES as AWAY_MAX_MINUTES, MIN_MINUTES as AWAY_MIN_MINUTES,
    MINUTES_KEY as AWAY_MINUTES_KEY, away_enabled, away_minutes,
)
from core.notification_burst import BURST_LIMIT, BURST_LIMIT_MAX, BURST_LIMIT_MIN, burst_limit
from core.unread_badge import (
    TITLE_POSITION_KEY, TITLE_POSITIONS, TITLE_UNIT_KEY, TITLE_UNITS,
    title_counts_messages, title_unread_first)
from core.chat_lock_vault import AUTO_LOCK_MINUTE_OPTIONS
from ui.dialogs import engine_picker
from core.i18n import LANGUAGE_NAMES
from update_replace import ACTION_ASK, ACTION_NOTIFY
from ui.dialogs.sound_file_picker import browse_label, pick_sound_file
from core.alert_tones import CUSTOM_PATH_CHECK_DELAY_MS, alert_tone_previewable
from ui.dialogs.foreground_sound_choice import ForegroundSoundChoice
from core.sound_system import (
    SOUND_EVENTS, discover_alert_tone_choices, resolve_alert_tone_path,
    DEFAULT_PACK_ID, import_soundpack, AlertPreviewController, sound_event_enabled,
    sound_event_label_key, classic_sounds_installed,
)
from core.sound_selection import MODE_WHATSAPP, current_mode
from app_paths import _outer_exe_dir
from core.audio_devices import (
    enumerate_output_devices, enumerate_input_devices, test_input_device,
)
from core.spell_checker import SPELL_CHECK_MODES, spell_check_mode
from core.emoticons import emoticon_setting_enabled
from core.notification_manager import (
    GROUP_TOAST_ORDERS, NOTIFICATION_CONTENT_LEVELS,
)
from core.attachment_types import PASTED_AUDIO_MODES
from core.reaction_shortcuts import (
    DEFAULT_QUICK_REACTIONS,
    assign_quick_reaction,
    fixed_quick_reactions,
)
from ui.dialogs.emoji_picker import choose_reaction_emoji
from ui.dialogs.ai_settings_page import AISettingsPage
from ui.dialogs.transcription_tab import TranscriptionTabMixin
from ui.dialogs.transcription_external import ExternalModelsMixin
from ui.dialogs.transcription_whisper_cpp import WhisperCppMixin
from ui.dialogs.transcription_background import TranscriptionBackgroundTabMixin
from ui.dialogs.transcription_model_marks import TranscriptionModelMarksMixin
from ui.dialogs.transcription_cache import TranscriptionCacheMixin
from ui.dialogs.transcription_options import TranscriptionOptionsMixin
from ui.dialogs.transcription_queue import TranscriptionQueueMixin
from ui.dialogs.transcription_reuse import TranscriptionReuseMixin
from ui.dialogs.transcription_windows import TranscriptionWindowsMixin
from ui.dialogs.advanced_tab import AdvancedTabMixin
from ui.dialogs.noise_reducer_dialog import NoiseReducerButtonMixin
from ui.dialogs.neteq_component_dialog import NetEqComponentButtonMixin
from ui.dialogs.voice_recording_options import VoiceRecordingOptionsMixin
from ui.dialogs.reading_position_options import ReadingPositionOptionsMixin
from ui.dialogs.font_scale_options import FontScaleOptionsMixin
from ui.dialogs.appearance_options import AppearanceOptionsMixin
from ui.dialogs.status_bar_options import StatusBarOptionsMixin
from ui.dialogs.message_reading_options import MessageReadingOptionsMixin
from ui.dialogs.copy_format_options import CopyFormatOptionsMixin
from ui.dialogs.transcription_result_field import TranscriptionResultFieldMixin
from ui.dialogs.transcription_precision import TranscriptionPrecisionMixin
from ui.dialogs.shortcuts_tab import ShortcutsTabMixin
from ui.dialogs.settings_lazy import LazyUnitsMixin, ready, wanted
from ui.dialogs.settings_pages import (
    ScrollingPage, SettingsPages, SubPageDialog, is_search_shortcut)

# Win32 modifier constants for RegisterHotKey
_MOD_ALT     = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT   = 0x0004
_MOD_WIN     = 0x0008
# The order of the "update ready" choice's items (update_replace.py).
_UPDATE_READY_ACTIONS = (ACTION_ASK, ACTION_NOTIFY)


class _HotkeyCaptureAccessible(wx.Accessible):
    """Expose the hotkey capture field as a real hotkey field to screen readers."""

    def __init__(self, ctrl, name=""):
        super().__init__()
        self._ctrl = ctrl
        self._name = name

    def SetNameText(self, name: str):
        self._name = name

    def GetName(self, childId):
        return (wx.ACC_OK, self._name or self._ctrl.GetHint())

    def GetRole(self, childId):
        return (wx.ACC_OK, wx.ROLE_SYSTEM_HOTKEYFIELD)

    def GetValue(self, childId):
        return (wx.ACC_OK, self._ctrl.GetValue())

    def GetDescription(self, childId):
        return (wx.ACC_OK, self._ctrl.GetHint())


class _HotkeyCapture(wx.TextCtrl):
    """
    TextCtrl that captures the next key combination pressed while focused and
    stores it as (vk, mod) for use with RegisterHotKey.

    Tab / Shift+Tab always navigate focus normally.
    Delete or Backspace clears the hotkey.
    A combination with Ctrl or Alt (e.g. Ctrl+Shift+W, Win+Ctrl+W) is recorded;
    the Windows key may be part of it.
    """

    def __init__(self, parent, accessible_name=""):
        # No TE_READONLY — that flag removes the control from the Tab order on
        # Windows, making it unreachable for screen-reader users.  Character
        # insertion is blocked via EVT_CHAR instead.
        super().__init__(parent, style=wx.TE_PROCESS_ENTER)
        self._vk  = 0
        self._mod = 0
        # The name is the label of the field, which may carry its Alt key.
        accessible_name = accessible_name.replace("&", "")
        self._accessible = _HotkeyCaptureAccessible(self, accessible_name)
        self.SetName(accessible_name)
        self.SetAccessible(self._accessible)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.Bind(wx.EVT_CHAR,     self._on_char)
        self.Bind(wx.EVT_SET_FOCUS, self._on_focus)

    def SetAccessibleName(self, name: str):
        name = name.replace("&", "")
        self.SetName(name)
        self._accessible.SetNameText(name)

    def _on_focus(self, event):
        self.SelectAll()
        event.Skip()

    def _on_char(self, event):
        # Block all character input; Tab is allowed through for focus traversal.
        if event.GetKeyCode() == wx.WXK_TAB:
            event.Skip()

    def _on_key_down(self, event):
        vk = event.GetRawKeyCode()

        # Tab / Shift+Tab: always let focus move normally.
        if vk == wx.WXK_TAB:
            event.Skip()
            return

        # Pure modifier keys (Ctrl, Alt, Shift, Win) — wait for a non-modifier.
        if vk in (0, 0x10, 0x11, 0x12, 0x5B, 0x5C):
            event.Skip()
            return

        # Delete / Backspace: clear the captured hotkey.
        if clears_hotkey(vk, event.ControlDown() or event.AltDown()
                         or event.ShiftDown() or event.MetaDown()):
            self._vk  = 0
            self._mod = 0
            self.SetValue("")
            return

        mod = 0
        if event.ControlDown(): mod |= _MOD_CONTROL
        if event.AltDown():     mod |= _MOD_ALT
        if event.ShiftDown():   mod |= _MOD_SHIFT
        if event.MetaDown():    mod |= _MOD_WIN

        # Require Ctrl or Alt so that plain letters and Shift+Tab don't capture.
        if not (mod & (_MOD_CONTROL | _MOD_ALT)):
            return  # consume silently — EVT_CHAR is also blocked by _on_char

        self._vk  = vk
        self._mod = mod
        from main_window.win32_helpers import _vk_mod_to_str
        self.SetValue(_vk_mod_to_str(vk, mod))


from core.utils import DEFAULT_SETTINGS, SEARCH_NORMALIZATION_MODES, search_normalization_mode, GROUP_MEDIA_TYPES, AUTO_DOWNLOAD_MEDIA_TYPES
from core import local_api_port, save_location
from core import message_drafts
from core.profile_backup import (
    CLOSE_HOURS_MINIMUM, DEFAULT_CLOSE_HOURS, DEFAULT_LIVE_HOURS, LIVE_HOURS_MINIMUM,
    parse_hours_field, stored_hours,
    size_text as snapshot_size_text,
)
from core.type_ahead_controls import TypeAheadChoice, TypeAheadComboBox, TypeAheadListBox


def ensure_default_settings_file():
    """Ensure settings.json and settings_default.json exist, generating them from fallback dict if missing."""
    try:
        from app_paths import data_path, resource_path
        import shutil
        import json

        default_file = resource_path("data", "settings_default.json")
        if not os.path.isfile(default_file):
            try:
                os.makedirs(os.path.dirname(default_file), exist_ok=True)
                with open(default_file, "w", encoding="utf-8") as f:
                    json.dump(DEFAULT_SETTINGS, f, indent=4)
            except Exception:
                pass

        settings_file = data_path("settings.json")
        if not os.path.isfile(settings_file):
            os.makedirs(os.path.dirname(settings_file), exist_ok=True)
            if os.path.isfile(default_file):
                shutil.copy2(default_file, settings_file)
            else:
                with open(settings_file, "w", encoding="utf-8") as f:
                    json.dump(DEFAULT_SETTINGS, f, indent=4)
            return True
    except Exception:
        pass
    return False


#: Radio labels for Settings > General > notification content, in the order
#: of core.notification_manager.NOTIFICATION_CONTENT_LEVELS.
NOTIFICATION_CONTENT_LABEL_KEYS = (
    "notification_content_full",
    "notification_content_name",
    "notification_content_sound",
)

#: Radio labels for the group toast order, in the order of
#: core.notification_manager.GROUP_TOAST_ORDERS.
GROUP_TOAST_ORDER_LABEL_KEYS = (
    "group_toast_order_participant",
    "group_toast_order_group",
)


def chat_lock_tab_visible(main_window) -> bool:
    """Whether Settings may show the "Locked chats" tab at all.

    A vault the user chose to hide (hide_navigation) must not be advertised
    by an always-visible tab whose button unlocks with the PIN alone -- that
    would skip the secret search code and give away that a vault exists. It
    stays reachable while the vault is already unlocked (the user got in via
    the secret code) and while none was ever set up. Mirrors
    MainWindow.chat_lock_navigation_visible(): no vault object -> hidden.
    """
    vault = getattr(main_window, "_chat_lock_vault", None)
    if vault is None:
        return False
    if not vault.configured or not vault.hide_navigation:
        return True
    return bool(getattr(main_window, "_chat_lock_unlocked", False))


def _virtual_buffer_selected(dialog) -> bool:
    """Whether the virtual buffer is ticked now (or saved on, if the
    Accessibility page has not been built yet)."""
    if ready(dialog, "accessibility"):
        check = getattr(dialog, "_virtual_buffer_check", None)
        if check is not None:
            return bool(check.GetValue())
    mw = getattr(dialog, "main_window", None)
    settings = getattr(mw, "settings", None) or {}
    return bool(settings.get("accessibility", {}).get("virtual_buffer_enabled", False))


class SettingsDialog(LazyUnitsMixin, ShortcutsTabMixin, TranscriptionTabMixin, ExternalModelsMixin, WhisperCppMixin,
                     TranscriptionPrecisionMixin, TranscriptionResultFieldMixin,
                     TranscriptionBackgroundTabMixin, TranscriptionModelMarksMixin,
                     TranscriptionQueueMixin, TranscriptionCacheMixin,
                     TranscriptionOptionsMixin, TranscriptionReuseMixin,
                     TranscriptionWindowsMixin, AdvancedTabMixin, NoiseReducerButtonMixin,
                     NetEqComponentButtonMixin,
                     VoiceRecordingOptionsMixin, ReadingPositionOptionsMixin, FontScaleOptionsMixin, AppearanceOptionsMixin, StatusBarOptionsMixin,
                     MessageReadingOptionsMixin,
                     CopyFormatOptionsMixin,
                     wx.Dialog):
    """Settings dialog with a General, Connection, and Audio playback tab."""

    _AUDIO_SPEED_STEPS = [1.0, 1.5, 2.0]

    def __init__(self, parent):
        self.main_window = parent
        i18n = self.main_window.i18n
        super().__init__(
            parent,
            title=i18n.t("settings_title"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self._lang_codes = list(LANGUAGE_NAMES.keys())
        self._restart_required = False
        # Dirty-tracking for the Apply button — see _mark_dirty()'s docstring.
        self._dirty = False
        self._loading_values = False
        self._built_units = set()
        self._building_units = set()
        self._failed_units = set()
        self._fitted_pages = set()
        self._build_ui()
        self._apply_btn.Hide()
        # Catches every checkbox/radio/combo/choice/text change anywhere in the
        # dialog via wx's normal command-event propagation (a control-level
        # handler that doesn't call event.Skip() would otherwise swallow it —
        # see _mark_dirty()'s docstring for the handlers that needed one
        # added). The controls are built and filled with _loading_values on
        # (settings_lazy.py), which covers the SetValue()-driven text events
        # that fires, whichever page is built and however late.
        self.Bind(wx.EVT_CHECKBOX, self._mark_dirty)
        self.Bind(wx.EVT_RADIOBUTTON, self._mark_dirty)
        # A wx.RadioBox is not a group of wx.RadioButtons and fires its own
        # event type: without this the transcription tab's device picker was
        # the one control in the whole dialog that could be changed without
        # the Apply button ever appearing.
        self.Bind(wx.EVT_RADIOBOX, self._mark_dirty)
        self.Bind(wx.EVT_COMBOBOX, self._mark_dirty)
        self.Bind(wx.EVT_CHOICE, self._mark_dirty)
        self.Bind(wx.EVT_TEXT, self._mark_dirty)
        self.Bind(wx.EVT_SPINCTRL, self._mark_dirty)
        # Bound after _build_ui(): AddPage() itself fires this event while the
        # notebook is being built, and the transcription tab must not count
        # that as having been shown.
        self._notebook.Bind(
            wx.EVT_NOTEBOOK_PAGE_CHANGED, self._on_settings_page_changed
        )
        self.Fit()
        self.SetMinSize((360, -1))
        self.Centre()
        # Enter on the sound events list must toggle the selected event, not
        # trigger the dialog's default OK button — EVT_CHAR_HOOK fires before
        # that default-button handling, so it's the only reliable place to
        # intercept Enter (Space alone is caught fine by the list's own
        # EVT_KEY_DOWN handler, since Space has no such competing default).
        self.Bind(wx.EVT_CHAR_HOOK, self._on_dialog_char_hook)
        # Opens on the search field; Tab goes to the categories, and only Tab
        # from a category enters its options.
        self._notebook.search_field.SetFocus()
        wx.CallAfter(self._notebook.search_field.SetFocus)

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _format_speed(self, speed: float) -> str:
        """Format a speed float as a locale-sensitive label (e.g. '1,5×')."""
        sep = self.main_window.i18n.t("decimal_separator")
        return f"{speed:.1f}".replace(".", sep) + "×"

    # ── UI construction ──────────────────────────────────────────────────────

    def _build_ui(self):
        """The window around the options: the search, the categories, an empty
        page for each and an empty window for each button. What goes inside
        each one is built when it is first needed (settings_lazy.py), from
        the methods below.
        """
        i18n = self.main_window.i18n

        self._notebook = SettingsPages(
            self, before_show=self._ensure_page_of_index,
            before_search=self._load_units_for_search)

        self._general_page = wx.Panel(self._notebook)
        self._notebook.AddPage(self._general_page, i18n.t("tab_general"))

        # Scrollable, like the AI page: this tab holds more options than a
        # screen is tall. On a plain panel the sizer then squeezes whatever is
        # past the bottom edge down to a height of zero, and NVDA, which
        # decides by geometry which group box a control sits in, no longer
        # finds the radio buttons inside their box and finds the NEXT control
        # inside it instead: "Posição para anunciar itens selecionados" was
        # read on the checkbox after the group and not on its radio buttons.
        self._ui_page = ScrolledPanel(self._notebook)
        self._notebook.AddPage(self._ui_page, i18n.t("tab_ui"))
        self._accessibility_page = wx.Panel(self._notebook)
        self._notebook.AddPage(self._accessibility_page, i18n.t("tab_accessibility"))
        self._audio_devices_page = ScrollingPage(self._notebook)
        self._notebook.AddPage(self._audio_devices_page, i18n.t("tab_audio"))
        self._sound_events_page = ScrollingPage(self._notebook)
        self._alert_page = self._sound_events_page
        self._notebook.AddPage(self._sound_events_page, i18n.t("tab_event_sounds"))
        self._storage_page = ScrollingPage(self._notebook)
        self._files_page = self._storage_page
        self._notebook.AddPage(self._storage_page, i18n.t("tab_storage"))
        # Native checkboxes keep the complete feature reachable and clearly
        # announced by NVDA/JAWS/Narrator without a custom accessibility layer.
        self._calls_page = wx.Panel(self._notebook)
        self._notebook.AddPage(self._calls_page, i18n.t("tab_calls"))

        # The AI and Transcription pages make their own panel, so they go
        # inside one that holds their place in the list until then.
        self._ai_holder = wx.Panel(self._notebook)
        self._notebook.AddPage(self._ai_holder, i18n.t("tab_ai_accessibility"))
        self._transcription_holder = wx.Panel(self._notebook)
        self._notebook.AddPage(self._transcription_holder, i18n.t("tab_transcription"))
        self._whatsapp_page = wx.Panel(self._notebook)
        self._notebook.AddPage(self._whatsapp_page, i18n.t("wa_settings_dialog_title"))
        self._conn_page = wx.Panel(self._notebook)
        # Connection is the last category but one: rarely needed, so out of the
        # way. Advanced comes after it: options most people never need.
        self._notebook.AddPage(self._conn_page, i18n.t("tab_connection"))
        self._advanced_page = wx.Panel(self._notebook)
        self._notebook.AddPage(self._advanced_page, i18n.t("tab_advanced"))

        # The windows opened from a button on a page.
        self._notifications_dialog = SubPageDialog(
            self, i18n.t("general_notifications_button").replace("&", ""), i18n.t("ok"),
            on_change=self._mark_dirty, build=lambda: self._ensure_unit("notifications"))
        self._speech_dialog = SubPageDialog(
            self, i18n.t("tab_speech_content").replace("&", ""), i18n.t("ok"),
            on_change=self._mark_dirty, build=lambda: self._ensure_unit("speech"))
        self._audio_dialog = SubPageDialog(
            self, i18n.t("tab_audio_playback").replace("&", ""), i18n.t("ok"),
            on_change=self._mark_dirty, build=lambda: self._ensure_unit("audio_playback"))
        self._backup_dialog = SubPageDialog(
            self, i18n.t("tab_profile_backup").replace("&", ""), i18n.t("ok"),
            on_change=self._mark_dirty, build=lambda: self._ensure_unit("backup"))
        self._reactions_dialog = SubPageDialog(
            self, i18n.t("tab_reactions").replace("&", ""), i18n.t("ok"),
            on_change=self._mark_dirty, build=lambda: self._ensure_unit("reactions"))
        self._chat_lock_dialog = SubPageDialog(
            self, i18n.t("locked_chats").replace("&", ""), i18n.t("ok"),
            on_change=self._mark_dirty, build=lambda: self._ensure_unit("chat_lock"))
        self._messages_dialog = SubPageDialog(
            self, i18n.t("ui_messages_button").replace("&", ""), i18n.t("ok"),
            on_change=self._mark_dirty, build=lambda: self._ensure_unit("messages"))
        self._chats_dialog = SubPageDialog(
            self, i18n.t("ui_chats_button").replace("&", ""), i18n.t("ok"),
            on_change=self._mark_dirty, build=lambda: self._ensure_unit("chats"))
        self._confirmations_dialog = SubPageDialog(
            self, i18n.t("customization_confirmations").replace("&", ""), i18n.t("ok"),
            on_change=self._mark_dirty, build=lambda: self._ensure_unit("confirmations"))
        self._shortcuts_dialog = SubPageDialog(
            self, i18n.t('tab_shortcuts').replace('&', ''), i18n.t('ok'),
            on_change=self._mark_dirty, build=lambda: self._ensure_unit("shortcuts"))
        self._shortcuts_dialog.SetMinSize((640, 460))
        self._whatsapp_privacy_dialog = SubPageDialog(
            self, i18n.t("wa_settings_tab_privacy").replace("&", ""), i18n.t("ok"),
            first_open=lambda: self._whatsapp_privacy_panel.load(),
            build=lambda: self._ensure_unit("whatsapp_privacy"))
        self._whatsapp_profile_dialog = SubPageDialog(
            self, i18n.t("wa_settings_tab_profile").replace("&", ""), i18n.t("ok"),
            first_open=lambda: self._whatsapp_profile_panel.load(),
            build=lambda: self._ensure_unit("whatsapp_profile"))
        self._chat_lock_tab_shown = chat_lock_tab_visible(self.main_window)

        # Searched like the page's own options, once they are built.
        add = self._notebook.add_subpage
        index_of = self._notebook.FindPage
        add(0, i18n.t("general_notifications_button").replace("&", ""), "_notifications_page",
            lambda control=None: self._notifications_dialog.open(control))
        add(index_of(self._accessibility_page), i18n.t("tab_speech_content").replace("&", ""),
            "_speech_page", lambda control=None: self._speech_dialog.open(control))
        add(index_of(self._audio_devices_page),
            i18n.t("tab_audio_playback").replace("&", ""), "_audio_page",
            lambda control=None: self._audio_dialog.open(control))
        if engines.uses_profile_backup(engines.loaded_engine(self.main_window)):
            add(index_of(self._storage_page),
                i18n.t("tab_profile_backup").replace("&", ""), "_profile_backup_page",
                lambda control=None: self._backup_dialog.open(control))
        add(index_of(self._ai_holder), i18n.t("ai_auto_button").replace("&", "").rstrip(".… "),
            "_ai_page.auto_panel", lambda control=None: self._ai_page.open_auto(control))
        add(index_of(self._ai_holder), i18n.t("ai_kinds_button").replace("&", "").rstrip(".… "),
            "_ai_page.kinds_panel", lambda control=None: self._ai_page.open_kinds(control))
        add(index_of(self._ai_holder), i18n.t("ai_usage_button").replace("&", "").rstrip(".… "),
            "_ai_page.usage_panel", lambda control=None: self._ai_page.open_usage(control))
        add(index_of(self._ai_holder), i18n.t("ai_routes_button").replace("&", "").rstrip(".… "),
            "_ai_page.routes_panel", lambda control=None: self._ai_page.open_routes(control))
        add(index_of(self._whatsapp_page),
            i18n.t("wa_settings_tab_privacy").replace("&", ""), "_whatsapp_privacy_panel",
            lambda control=None: self._whatsapp_privacy_dialog.open(control))
        add(index_of(self._whatsapp_page),
            i18n.t("wa_settings_tab_profile").replace("&", ""), "_whatsapp_profile_panel",
            lambda control=None: self._whatsapp_profile_dialog.open(control))
        add(index_of(self._ui_page),
            i18n.t("ui_messages_button").replace("&", ""), "_messages_page",
            lambda control=None: self._messages_dialog.open(control))
        add(index_of(self._ui_page),
            i18n.t("tab_reactions").replace("&", ""), "_reactions_page",
            lambda control=None: self._reactions_dialog.open(control))
        if self._chat_lock_tab_shown:
            add(index_of(self._ui_page),
                i18n.t("ui_chats_button").replace("&", "") + ": "
                + i18n.t("locked_chats").replace("&", ""), "_chat_lock_page",
                lambda control=None: self._chat_lock_dialog.open(control))
        add(index_of(self._ui_page),
            i18n.t("ui_chats_button").replace("&", ""), "_chats_page",
            lambda control=None: self._chats_dialog.open(control))
        add(index_of(self._ui_page),
            i18n.t("customization_confirmations").replace("&", ""), "_confirmations_page",
            lambda control=None: self._confirmations_dialog.open(control))
        add(index_of(self._ui_page),
            i18n.t('tab_shortcuts').replace('&', ''), "_shortcuts_page",
            lambda control=None: self._shortcuts_dialog.open(control))

        # ── Button row ───────────────────────────────────────────────────────
        btn_sizer = wx.StdDialogButtonSizer()
        self._ok_btn = wx.Button(self, wx.ID_OK, label=i18n.t("ok"))
        self._cancel_btn = wx.Button(self, wx.ID_CANCEL, label=i18n.t("cancel"))
        self._apply_btn = wx.Button(self, wx.ID_APPLY, label=i18n.t("apply"))
        btn_sizer.AddButton(self._ok_btn)
        btn_sizer.AddButton(self._cancel_btn)
        btn_sizer.AddButton(self._apply_btn)
        btn_sizer.Realize()

        main_sizer = wx.BoxSizer(wx.VERTICAL)
        # Search field, list of categories and the chosen page: the book that
        # used to be a row of tabs (see ui/dialogs/settings_pages.py).
        main_sizer.Add(self._notebook.build_navigation(self), 1, wx.EXPAND | wx.ALL, 5)
        self._notebook.ChangeSelection(0)
        self._refresh_search_texts()
        main_sizer.Add(btn_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.SetSizer(main_sizer)

        self._ok_btn.Bind(wx.EVT_BUTTON, self._on_ok)
        self._cancel_btn.Bind(wx.EVT_BUTTON, self._on_cancel)
        self._apply_btn.Bind(wx.EVT_BUTTON, self._on_apply)

    def _build_general_controls(self):
        """The General page, the one that opens first."""
        i18n = self.main_window.i18n
        gen_sizer = wx.BoxSizer(wx.VERTICAL)

        # Kept on self so _refresh_dialog_labels() can re-translate it after
        # Apply; an inline StaticText can never be relabelled.
        self._language_label = wx.StaticText(self._general_page, label=i18n.t("language_label"))
        gen_sizer.Add(self._language_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._lang_combo = TypeAheadComboBox(
            self._general_page,
            style=wx.CB_READONLY,
            choices=list(LANGUAGE_NAMES.values()),
        )
        gen_sizer.Add(self._lang_combo, 0, wx.EXPAND | wx.ALL, 8)


        self._notifications_btn = wx.Button(
            self._general_page, label=i18n.t("general_notifications_button")
        )
        gen_sizer.Add(self._notifications_btn, 0, wx.ALL, 8)
        self._notifications_btn.Bind(wx.EVT_BUTTON, lambda e: self._notifications_dialog.open())

        # Turns the checking itself off, not just its sound: set to off, the
        # message field never calls into the Windows spell-check COM service
        # at all (see ConversationsPanel._spell_check_enabled()). Silencing
        # only the cue is already possible per-event under Eventos Sonoros.
        #
        # Radio group, not a checkbox: Windows has a spelling setting of its
        # own (Settings > Time & language > Typing > Spelling), and following
        # it is the right default — but a checkbox that silently lost to
        # Windows would announce a state the app does not actually have, and
        # every control here is read out loud. Three options say what is
        # really going on and leave the override available.
        self._spell_check_radio = wx.RadioBox(
            self._general_page,
            label=i18n.t("spell_check_label"),
            choices=[
                i18n.t("spell_check_mode_windows"),
                i18n.t("spell_check_mode_on"),
                i18n.t("spell_check_mode_off"),
            ],
            majorDimension=1,
            style=wx.RA_SPECIFY_COLS,
        )
        gen_sizer.Add(self._spell_check_radio, 0, wx.EXPAND | wx.ALL, 8)

        # Next to spell checking: both act on what is typed in the message
        # field. Read live by ConversationsPanel on every keystroke.
        self._convert_emoticons_check = wx.CheckBox(
            self._general_page, label=i18n.t("convert_emoticons_label")
        )
        gen_sizer.Add(self._convert_emoticons_check, 0, wx.ALL, 8)

        # Radio group, not a checkbox: the two folding levels are different
        # trades, not "more of the same", so the user picks one rather than
        # discovering NFKD's extra rewrites by surprise (see
        # core.utils.normalize_for_search).
        self._search_norm_radio = wx.RadioBox(
            self._general_page,
            label=i18n.t("search_normalization_label"),
            choices=[
                i18n.t("search_normalization_off"),
                i18n.t("search_normalization_nfd"),
                i18n.t("search_normalization_nfkd"),
            ],
            majorDimension=1,
            style=wx.RA_SPECIFY_COLS,
        )
        gen_sizer.Add(self._search_norm_radio, 0, wx.EXPAND | wx.ALL, 8)

        self._autostart_check = wx.CheckBox(
            self._general_page, label=i18n.t("autostart_label")
        )
        gen_sizer.Add(self._autostart_check, 0, wx.ALL, 8)

        # Registers WinZapp for whatsapp: links (group invitations, chats and
        # call links opened from a browser or another program). One scheme,
        # so one option: Windows has a single handler for it. Windows only:
        # the association is a registry entry, see
        # core/whatsapp_link_association.py.
        self._whatsapp_links_check = wx.CheckBox(
            self._general_page, label=i18n.t("whatsapp_links_label")
        )
        self._whatsapp_links_check.Show(sys.platform == "win32")
        gen_sizer.Add(self._whatsapp_links_check, 0, wx.ALL, 8)

        self._updates_check = wx.CheckBox(
            self._general_page, label=i18n.t("updates_label")
        )
        gen_sizer.Add(self._updates_check, 0, wx.ALL, 8)

        # Alpha channel opt-in: with this ticked the updater also considers the
        # per-commit alpha builds published by .github/workflows/alpha-release.yml
        # (see select_release() in client/updater.py). Placed right under the
        # updates checkbox it depends on, so it reads as a sub-option in tab
        # order too.
        self._alpha_updates_check = wx.CheckBox(
            self._general_page, label=i18n.t("alpha_updates_label")
        )
        self._alpha_updates_check.SetToolTip(i18n.t("alpha_updates_tooltip"))
        gen_sizer.Add(self._alpha_updates_check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        # Off by default: an accepted update (WinZapp's or the WPPConnect
        # Server's) downloads with no progress window, and the app is only
        # interrupted once it is ready to install (update_background.py).
        self._background_updates_check = wx.CheckBox(
            self._general_page, label=i18n.t("background_updates_label")
        )
        gen_sizer.Add(self._background_updates_check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        # Off by default: updates download on their own and install when the
        # user exits WinZapp, with no relaunch (update_on_exit.py).
        self._update_on_exit_check = wx.CheckBox(
            self._general_page, label=i18n.t("update_on_exit_label")
        )
        gen_sizer.Add(self._update_on_exit_check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        # What closing the window (X, Alt+F4) does (main_window/close_action.py).
        # A drop-down rather than three radio buttons: the page has no Alt
        # letters left for three more controls in every language.
        self._close_action_label = wx.StaticText(
            self._general_page, label=i18n.t("close_action_label"))
        gen_sizer.Add(self._close_action_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self._close_action_choice = TypeAheadChoice(
            self._general_page, choices=self._close_action_items())
        self._close_action_choice.SetSelection(0)
        gen_sizer.Add(self._close_action_choice, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        # What a WinZapp update downloaded in the background does when it
        # finishes (update_replace.py): ask to install it, or only say it is
        # ready. Independent of the install-on-exit option above.
        self._update_ready_label = wx.StaticText(
            self._general_page, label=i18n.t("update_ready_action_label"))
        gen_sizer.Add(self._update_ready_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._update_ready_choice = TypeAheadChoice(
            self._general_page,
            choices=[i18n.t("update_ready_action_ask"), i18n.t("update_ready_action_notify")])
        self._update_ready_choice.SetSelection(0)
        gen_sizer.Add(self._update_ready_choice, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._hotkey_label = wx.StaticText(self._general_page, label=i18n.t("global_hotkey_label"))
        gen_sizer.Add(
            self._hotkey_label,
            0, wx.LEFT | wx.TOP | wx.RIGHT, 8,
        )
        self._hotkey_field = _HotkeyCapture(
            self._general_page,
            accessible_name=i18n.t("global_hotkey_label"),
        )
        self._hotkey_field.SetHint(i18n.t("global_hotkey_hint"))
        gen_sizer.Add(self._hotkey_field, 0, wx.EXPAND | wx.ALL, 8)

        self._switch_behavior_box = wx.StaticBox(
            self._general_page, label=i18n.t("acc_switch_behavior_label")
        )
        switch_behavior_sizer = wx.StaticBoxSizer(self._switch_behavior_box, wx.VERTICAL)

        self._switch_behavior_single_rb = wx.RadioButton(
            self._general_page,
            label=i18n.t("acc_switch_behavior_single"),
            style=wx.RB_GROUP,
        )
        switch_behavior_sizer.Add(self._switch_behavior_single_rb, 0, wx.LEFT | wx.TOP, 5)

        self._switch_behavior_keep_open_rb = wx.RadioButton(
            self._general_page,
            label=i18n.t("acc_switch_behavior_keep_open"),
        )
        switch_behavior_sizer.Add(self._switch_behavior_keep_open_rb, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 5)

        gen_sizer.Add(switch_behavior_sizer, 0, wx.EXPAND | wx.ALL, 8)

        # Away mode (core/away_mode.py): offline and nothing marked read after
        # this many minutes without a key or a click in WinZapp.
        self._away_enabled_cb = wx.CheckBox(
            self._general_page, label=i18n.t("ui_away_enabled")
        )
        gen_sizer.Add(self._away_enabled_cb, 0, wx.ALL, 8)
        self._away_minutes_label = wx.StaticText(
            self._general_page, label=i18n.t("ui_away_minutes_label")
        )
        gen_sizer.Add(self._away_minutes_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self._away_minutes_spin = wx.SpinCtrl(
            self._general_page, min=AWAY_MIN_MINUTES, max=AWAY_MAX_MINUTES,
            initial=AWAY_DEFAULT_MINUTES,
        )
        gen_sizer.Add(self._away_minutes_spin, 0, wx.ALL, 8)
        self._away_minutes_spin.Bind(wx.EVT_SPINCTRL, self._mark_dirty)
        self._away_enabled_cb.Bind(wx.EVT_CHECKBOX, self._on_away_enabled_toggle)
        # Presence: online while at the computer, not only with the window focused.
        self._stay_online_cb = wx.CheckBox(
            self._general_page, label=i18n.t("ui_stay_online_in_background")
        )
        gen_sizer.Add(self._stay_online_cb, 0, wx.ALL, 8)

        self._general_page.SetSizer(gen_sizer)

    def _build_notifications_controls(self):
        """The window of the Notifications button."""
        i18n = self.main_window.i18n
        self._notifications_page = wx.Panel(self._notifications_dialog)
        notif_sizer = wx.BoxSizer(wx.VERTICAL)

        self._notifications_check = wx.CheckBox(
            self._notifications_page, label=i18n.t("notifications_label")
        )
        notif_sizer.Add(self._notifications_check, 0, wx.ALL, 8)

        # How much a background notification says (issue #258). A radio
        # group, like the spell-check one below, so the screen reader reads
        # the question and the chosen answer together. Only meaningful while
        # notifications are on, so it follows that box's state.
        self._notification_content_radio = wx.RadioBox(
            self._notifications_page,
            label=i18n.t("notification_content_label"),
            choices=[i18n.t(key) for key in NOTIFICATION_CONTENT_LABEL_KEYS],
            majorDimension=1,
            style=wx.RA_SPECIFY_COLS,
        )
        notif_sizer.Add(self._notification_content_radio, 0, wx.EXPAND | wx.ALL, 8)
        self._notifications_check.Bind(
            wx.EVT_CHECKBOX,
            lambda e: (self._sync_notification_content_enabled(), e.Skip()),
        )

        # Which name a group toast leads with. Toast text only; the spoken
        # announcement with the window active keeps its order.
        self._group_toast_order_radio = wx.RadioBox(
            self._notifications_page,
            label=i18n.t("group_toast_order_label"),
            choices=[i18n.t(key) for key in GROUP_TOAST_ORDER_LABEL_KEYS],
            majorDimension=1,
            style=wx.RA_SPECIFY_COLS,
        )
        notif_sizer.Add(self._group_toast_order_radio, 0, wx.EXPAND | wx.ALL, 8)

        self._keep_muted_silent_check = wx.CheckBox(
            self._notifications_page, label=i18n.t("keep_muted_chats_silent_when_open_label")
        )
        notif_sizer.Add(self._keep_muted_silent_check, 0, wx.ALL, 8)

        # Someone else's edit of a message (core/edit_alerts.py): spoken with
        # the window active, notified with it in the background. Each
        # conversation can depart from both in its data window.
        self._announce_edits_check = wx.CheckBox(
            self._notifications_page, label=i18n.t("announce_edited_messages_label")
        )
        notif_sizer.Add(self._announce_edits_check, 0, wx.ALL, 8)
        self._notify_edits_check = wx.CheckBox(
            self._notifications_page, label=i18n.t("notify_edited_messages_label")
        )
        notif_sizer.Add(self._notify_edits_check, 0, wx.ALL, 8)

        # A reaction to one of your messages: spoken, played and notified
        # (issue #922; core.notification_manager.reaction_notifications_enabled).
        self._notify_reactions_check = wx.CheckBox(
            self._notifications_page, label=i18n.t("notify_reactions_label")
        )
        notif_sizer.Add(self._notify_reactions_check, 0, wx.ALL, 8)

        # Which conversations the unread count in the tray icon and the
        # window title includes (core/unread_badge.py).
        self._discount_archived_check = wx.CheckBox(
            self._notifications_page, label=i18n.t("discount_archived_from_unread_badge_label")
        )
        notif_sizer.Add(self._discount_archived_check, 0, wx.ALL, 8)
        self._discount_muted_check = wx.CheckBox(
            self._notifications_page, label=i18n.t("discount_muted_from_unread_badge_label")
        )
        notif_sizer.Add(self._discount_muted_check, 0, wx.ALL, 8)

        # Window title: where the unread count goes and what it counts
        # (core/unread_badge.py, issue 919).
        self._title_position_label = wx.StaticText(
            self._notifications_page, label=i18n.t("window_title_position_label"))
        notif_sizer.Add(self._title_position_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self._title_position_choice = TypeAheadChoice(
            self._notifications_page,
            choices=[i18n.t("window_title_position_after"),
                     i18n.t("window_title_position_before")])
        self._title_position_choice.SetSelection(0)
        notif_sizer.Add(self._title_position_choice, 0, wx.ALL, 8)
        self._title_unit_label = wx.StaticText(
            self._notifications_page, label=i18n.t("window_title_unit_label"))
        notif_sizer.Add(self._title_unit_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self._title_unit_choice = TypeAheadChoice(
            self._notifications_page,
            choices=[i18n.t("window_title_unit_chats"),
                     i18n.t("window_title_unit_messages")])
        self._title_unit_choice.SetSelection(0)
        notif_sizer.Add(self._title_unit_choice, 0, wx.ALL, 8)

        # How many message notifications a burst may play per second
        # (core/notification_burst.py).
        self._notification_burst_label = wx.StaticText(
            self._notifications_page, label=i18n.t("notification_burst_limit_label")
        )
        notif_sizer.Add(self._notification_burst_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self._notification_burst_spin = wx.SpinCtrl(
            self._notifications_page, min=BURST_LIMIT_MIN, max=BURST_LIMIT_MAX,
            initial=BURST_LIMIT,
        )
        notif_sizer.Add(self._notification_burst_spin, 0, wx.ALL, 8)
        self._notification_burst_spin.Bind(wx.EVT_SPINCTRL, self._mark_dirty)

        self._tray_icon_check = wx.CheckBox(
            self._notifications_page, label=i18n.t("tray_show_icon")
        )
        notif_sizer.Add(self._tray_icon_check, 0, wx.ALL, 8)

        self._notifications_page.SetSizer(notif_sizer)
        self._notifications_dialog.set_body(self._notifications_page)

    def _build_interface_controls(self):
        """The Interface page: its buttons, each opening a window of options."""
        i18n = self.main_window.i18n
        ui_sizer = wx.BoxSizer(wx.VERTICAL)

        self._ui_page.SetSizer(ui_sizer)
        # scrollIntoView: Tab brings the focused option on screen.
        self._ui_page.SetupScrolling(scroll_x=False, rate_y=15, scrollIntoView=True)
        self._ui_sizer = ui_sizer

        # First on the page: a person who cannot read it needs it before the rest.
        self._build_font_scale_options(self._ui_page, ui_sizer)
        self._build_appearance_options(self._ui_page, ui_sizer)
        self._build_status_bar_options(self._ui_page, ui_sizer)

        # Off by default; read at startup (core/accessible_ab.py, issue #992).
        self._remove_shortcuts_check = wx.CheckBox(
            self._ui_page, label=i18n.t("ui_remove_button_shortcuts_label")
        )
        self._ui_sizer.Add(self._remove_shortcuts_check, 0, wx.ALL, 8)

        # Starts with the window hidden in the tray, at every start including
        # the restart after an update (main_window/start_hidden.py).
        self._start_hidden_check = wx.CheckBox(
            self._ui_page, label=i18n.t("start_hidden_label")
        )
        self._ui_sizer.Add(self._start_hidden_check, 0, wx.ALL, 8)

        self._messages_btn = wx.Button(self._ui_page, label=i18n.t("ui_messages_button"))
        self._ui_sizer.Add(self._messages_btn, 0, wx.ALL, 8)
        self._messages_btn.Bind(wx.EVT_BUTTON, lambda e: self._messages_dialog.open())

        # Between Messages and Conversations: reacting is about messages, but
        # its twelve slots are a group of their own.
        self._reactions_btn = wx.Button(self._ui_page, label=i18n.t("tab_reactions"))
        self._ui_sizer.Add(self._reactions_btn, 0, wx.ALL, 8)
        self._reactions_btn.Bind(wx.EVT_BUTTON, lambda e: self._reactions_dialog.open())

        # Which fields a copied message line holds, and in what order.
        self._build_copy_format_options(self._ui_page, self._ui_sizer)

        self._chats_btn = wx.Button(self._ui_page, label=i18n.t("ui_chats_button"))
        self._ui_sizer.Add(self._chats_btn, 0, wx.ALL, 8)
        self._chats_btn.Bind(wx.EVT_BUTTON, lambda e: self._chats_dialog.open())

        self._confirmations_btn = wx.Button(
            self._ui_page, label=i18n.t("customization_confirmations")
        )
        self._ui_sizer.Add(self._confirmations_btn, 0, wx.ALL, 8)
        self._confirmations_btn.Bind(wx.EVT_BUTTON, lambda e: self._confirmations_dialog.open())
        self._shortcuts_btn = wx.Button(self._ui_page, label=i18n.t('tab_shortcuts'))
        self._ui_sizer.Add(self._shortcuts_btn, 0, wx.ALL, 8)
        self._shortcuts_btn.Bind(wx.EVT_BUTTON, lambda e: self._shortcuts_dialog.open())
        # The two buttons were added after the page was set up for scrolling.
        self._ui_page.SetupScrolling(scroll_x=False, rate_y=15, scrollIntoView=True)

    def _build_accessibility_controls(self):
        """The Accessibility page."""
        i18n = self.main_window.i18n
        accessibility_sizer = wx.BoxSizer(wx.VERTICAL)

        self._extended_sr_compat_check = wx.CheckBox(
            self._accessibility_page, label=i18n.t("accessibility_extended_sr_compat_label")
        )
        accessibility_sizer.Add(self._extended_sr_compat_check, 0, wx.ALL, 8)

        self._sapi_fallback_check = wx.CheckBox(
            self._accessibility_page, label=i18n.t("accessibility_sapi_fallback_label")
        )
        accessibility_sizer.Add(self._sapi_fallback_check, 0, wx.ALL, 8)

        self._speak_in_background_check = wx.CheckBox(
            self._accessibility_page, label=i18n.t("accessibility_speak_in_background_label")
        )
        accessibility_sizer.Add(self._speak_in_background_check, 0, wx.ALL, 8)

        # Its keys start unbound: Settings > Keyboard shortcuts, System-wide.
        self._virtual_buffer_check = wx.CheckBox(
            self._accessibility_page, label=i18n.t("accessibility_virtual_buffer_label")
        )
        accessibility_sizer.Add(self._virtual_buffer_check, 0, wx.ALL, 8)
        self._virtual_buffer_check.Bind(
            wx.EVT_CHECKBOX, self._on_virtual_buffer_toggle,
        )
        # Off, the buffer's own speech is the only announcement: the screen
        # reader would read the toast as well.
        self._virtual_buffer_toasts_check = wx.CheckBox(
            self._accessibility_page, label=i18n.t("accessibility_virtual_buffer_toasts_label")
        )
        accessibility_sizer.Add(self._virtual_buffer_toasts_check, 0, wx.ALL, 8)

        self._accessibility_page.SetSizer(accessibility_sizer)

        self._spoken_content_btn = wx.Button(
            self._accessibility_page, label=i18n.t("tab_speech_content")
        )
        # Right after the extended compatibility box it depends on, on screen
        # and for Tab alike.
        accessibility_sizer.Insert(1, self._spoken_content_btn, 0, wx.ALL, 8)
        self._spoken_content_btn.MoveAfterInTabOrder(self._extended_sr_compat_check)
        self._spoken_content_btn.Bind(
            wx.EVT_BUTTON, lambda e: self._speech_dialog.open())
        self._extended_sr_compat_check.Bind(
            wx.EVT_CHECKBOX, self._on_extended_sr_compat_toggle)

    def _build_speech_controls(self):
        """The window of the Spoken content button."""
        i18n = self.main_window.i18n
        self._speech_page = wx.Panel(self._speech_dialog)
        speech_sizer = wx.BoxSizer(wx.VERTICAL)

        self._announce_typing_check = wx.CheckBox(
            self._speech_page, label=i18n.t("speech_announce_typing_label")
        )
        speech_sizer.Add(self._announce_typing_check, 0, wx.ALL, 8)

        self._announce_recording_check = wx.CheckBox(
            self._speech_page, label=i18n.t("speech_announce_recording_label")
        )
        speech_sizer.Add(self._announce_recording_check, 0, wx.ALL, 8)

        # "Pinned messages in this chat: N" when a chat opens (issue #848).
        self._announce_pinned_check = wx.CheckBox(
            self._speech_page, label=i18n.t("speech_announce_pinned_label")
        )
        speech_sizer.Add(self._announce_pinned_check, 0, wx.ALL, 8)

        self._announce_group_multiple_check = wx.CheckBox(
            self._speech_page, label=i18n.t("speech_announce_group_multiple_label")
        )
        speech_sizer.Add(self._announce_group_multiple_check, 0, wx.ALL, 8)

        self._announce_conversations_update_start_check = wx.CheckBox(
            self._speech_page, label=i18n.t("speech_announce_conversations_update_start_label")
        )
        speech_sizer.Add(self._announce_conversations_update_start_check, 0, wx.ALL, 8)

        self._announce_conversations_update_check = wx.CheckBox(
            self._speech_page, label=i18n.t("speech_announce_conversations_update_label")
        )
        speech_sizer.Add(self._announce_conversations_update_check, 0, wx.ALL, 8)

        self._announce_sync_progress_check = wx.CheckBox(
            self._speech_page, label=i18n.t("speech_announce_sync_progress_label")
        )
        speech_sizer.Add(self._announce_sync_progress_check, 0, wx.ALL, 8)

        self._announce_media_progress_check = wx.CheckBox(
            self._speech_page, label=i18n.t("speech_announce_media_progress_label")
        )
        speech_sizer.Add(self._announce_media_progress_check, 0, wx.ALL, 8)

        self._announce_link_previews_check = wx.CheckBox(
            self._speech_page, label=i18n.t("speech_announce_link_previews_label")
        )
        speech_sizer.Add(self._announce_link_previews_check, 0, wx.ALL, 8)

        self._announce_sync_check = wx.CheckBox(
            self._speech_page, label=i18n.t("announce_sync_events_label")
        )
        speech_sizer.Add(self._announce_sync_check, 0, wx.ALL, 8)

        self._speak_active_conv_check = wx.CheckBox(
            self._speech_page, label=i18n.t("speech_speak_active_conv_label")
        )
        speech_sizer.Add(self._speak_active_conv_check, 0, wx.ALL, 8)

        self._speak_other_conv_check = wx.CheckBox(
            self._speech_page, label=i18n.t("speech_speak_other_conv_label")
        )
        speech_sizer.Add(self._speak_other_conv_check, 0, wx.ALL, 8)

        # How each message row is read: how a message is read is a speech
        # option (issue #1124), next to the other announcements.
        self._build_message_reading_options(self._speech_page, speech_sizer)

        self._speech_page.SetSizer(speech_sizer)
        self._speech_dialog.set_body(self._speech_page)

    def _build_connection_controls(self):
        """The Connection page."""
        i18n = self.main_window.i18n
        conn_sizer = wx.BoxSizer(wx.VERTICAL)

        # The engine picker drives the (now hidden) custom-API switch below,
        # which stays the flag the rest of the client reads.
        (self._engine_label, self._engine_choice,
         self._engine_hint) = engine_picker.build_row(self._conn_page, conn_sizer, i18n)
        self._custom_api_check = wx.CheckBox(
            self._conn_page, label=i18n.t("connection_custom_api_label")
        )
        self._custom_api_check.Show(False)
        conn_sizer.Add(self._custom_api_check, 0, wx.ALL, 8)

        self._server_label = wx.StaticText(self._conn_page, label=i18n.t("connection_server_label"))
        conn_sizer.Add(self._server_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._server_field = wx.TextCtrl(self._conn_page, style=wx.TE_DONTWRAP)
        conn_sizer.Add(self._server_field, 0, wx.EXPAND | wx.ALL, 8)

        self._ws_server_label = wx.StaticText(self._conn_page, label=i18n.t("connection_ws_server_label"))
        conn_sizer.Add(self._ws_server_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._ws_server_field = wx.TextCtrl(self._conn_page, style=wx.TE_DONTWRAP)
        conn_sizer.Add(self._ws_server_field, 0, wx.EXPAND | wx.ALL, 8)

        self._port_label = wx.StaticText(self._conn_page, label=i18n.t("wpp_port_label"))
        conn_sizer.Add(self._port_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._port_field = make_number_field(self._conn_page, *PORT_RANGE, on_change=self._mark_dirty)
        conn_sizer.Add(self._port_field, 0, wx.EXPAND | wx.ALL, 8)

        self._api_key_label = wx.StaticText(self._conn_page, label=i18n.t("connection_api_key_label"))
        conn_sizer.Add(self._api_key_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._api_key_field = wx.TextCtrl(self._conn_page, style=wx.TE_DONTWRAP)
        conn_sizer.Add(self._api_key_field, 0, wx.EXPAND | wx.ALL, 8)

        self._conn_page.SetSizer(conn_sizer)

        self._custom_api_check.Bind(wx.EVT_CHECKBOX, self._on_custom_api_toggle)
        self._engine_choice.Bind(wx.EVT_CHOICE, self._on_engine_choice)

    def _build_audio_devices_controls(self):
        """The Audio page."""
        i18n = self.main_window.i18n
        adev_sizer = wx.BoxSizer(wx.VERTICAL)

        self._audio_input_label = wx.StaticText(
            self._audio_devices_page, label=i18n.t("audio_input_device_label")
        )
        adev_sizer.Add(self._audio_input_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._audio_input_combo = TypeAheadComboBox(self._audio_devices_page, style=wx.CB_READONLY)
        adev_sizer.Add(self._audio_input_combo, 0, wx.EXPAND | wx.ALL, 8)

        self._audio_output_label = wx.StaticText(
            self._audio_devices_page, label=i18n.t("audio_output_device_label")
        )
        adev_sizer.Add(self._audio_output_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._audio_output_combo = TypeAheadComboBox(self._audio_devices_page, style=wx.CB_READONLY)
        adev_sizer.Add(self._audio_output_combo, 0, wx.EXPAND | wx.ALL, 8)

        self._audio_effects_label = wx.StaticText(
            self._audio_devices_page, label=i18n.t("audio_effects_output_device_label")
        )
        adev_sizer.Add(self._audio_effects_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._audio_effects_combo = TypeAheadComboBox(self._audio_devices_page, style=wx.CB_READONLY)
        adev_sizer.Add(self._audio_effects_combo, 0, wx.EXPAND | wx.ALL, 8)

        self._noise_reduction_check = wx.CheckBox(
            self._audio_devices_page, label=i18n.t("noise_reduction_label")
        )
        adev_sizer.Add(self._noise_reduction_check, 0, wx.ALL, 8)
        # the model and the processor it runs on: in its own window
        self._build_noise_reducer_button(self._audio_devices_page, adev_sizer)
        self._build_voice_recording_options(self._audio_devices_page, adev_sizer)

        # What an audio file pasted into the message field (Ctrl+V) is sent
        # as, in the order of core.attachment_types.PASTED_AUDIO_MODES.
        self._pasted_audio_radio = wx.RadioBox(
            self._audio_devices_page,
            label=i18n.t("pasted_audio_label"),
            choices=[i18n.t("pasted_audio_as_audio"), i18n.t("pasted_audio_as_document")],
            majorDimension=1,
            style=wx.RA_SPECIFY_COLS,
        )
        adev_sizer.Add(self._pasted_audio_radio, 0, wx.EXPAND | wx.ALL, 8)

        # What is recorded and sent as voice, and how voice notes are opened,
        # moved here from the interface page with the other audio options.
        self._voice_focus_box = wx.StaticBox(
            self._audio_devices_page, label=i18n.t("ui_voice_record_focus_label")
        )
        voice_focus_sizer = wx.StaticBoxSizer(self._voice_focus_box, wx.VERTICAL)

        self._voice_focus_send_rb = wx.RadioButton(
            self._audio_devices_page,
            label=i18n.t("ui_voice_record_focus_send"),
            style=wx.RB_GROUP,
        )
        voice_focus_sizer.Add(self._voice_focus_send_rb, 0, wx.LEFT | wx.TOP, 5)

        self._voice_focus_discard_rb = wx.RadioButton(
            self._audio_devices_page, label=i18n.t("ui_voice_record_focus_discard")
        )
        voice_focus_sizer.Add(
            self._voice_focus_discard_rb, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 5
        )

        adev_sizer.Add(voice_focus_sizer, 0, wx.EXPAND | wx.ALL, 8)

        self._forward_voice_as_voice_cb = wx.CheckBox(
            self._audio_devices_page, label=i18n.t("ui_forward_voice_as_voice")
        )
        adev_sizer.Add(
            self._forward_voice_as_voice_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._voice_msg_mode_box = wx.StaticBox(
            self._audio_devices_page, label=i18n.t("ui_voice_message_mode_label")
        )
        voice_msg_sizer = wx.StaticBoxSizer(self._voice_msg_mode_box, wx.VERTICAL)

        self._voice_msg_mode_audio_rb = wx.RadioButton(
            self._audio_devices_page, label=i18n.t("ui_voice_message_mode_audio"), style=wx.RB_GROUP
        )
        voice_msg_sizer.Add(self._voice_msg_mode_audio_rb, 0, wx.LEFT | wx.TOP, 5)

        self._voice_msg_mode_voice_rb = wx.RadioButton(
            self._audio_devices_page, label=i18n.t("ui_voice_message_mode_voice_message")
        )
        voice_msg_sizer.Add(self._voice_msg_mode_voice_rb, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 5)

        adev_sizer.Add(voice_msg_sizer, 0, wx.EXPAND | wx.ALL, 8)

        # Off: Enter and Space play a voice message and Alt+Shift+N transcribes
        # it into its line. On: the two swap. The label says both halves, since
        # it is the only place the setting is explained.
        self._enter_transcribes_voice_cb = wx.CheckBox(
            self._audio_devices_page, label=i18n.t("ui_enter_transcribes_voice")
        )
        adev_sizer.Add(
            self._enter_transcribes_voice_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        # Silence the screen reader while recording: it belongs with the audio
        # options, not with what is spoken.
        self._silence_while_recording_check = wx.CheckBox(
            self._audio_devices_page, label=i18n.t("speech_silence_while_recording_label")
        )
        adev_sizer.Add(self._silence_while_recording_check, 0, wx.ALL, 8)

        # Playback options open from a button, in a window of their own.
        self._audio_playback_btn = wx.Button(
            self._audio_devices_page, label=i18n.t("tab_audio_playback")
        )
        adev_sizer.Add(self._audio_playback_btn, 0, wx.ALL, 8)

        self._audio_devices_page.SetSizer(adev_sizer)
        self._audio_devices_page.finish()
        self._audio_playback_btn.Bind(wx.EVT_BUTTON, lambda e: self._audio_dialog.open())

    def _build_sound_events_controls(self):
        """The Sound events page, with the alert tones."""
        i18n = self.main_window.i18n
        # Filled by _load_values(); created here so it belongs to this page's
        # unit (settings_lazy reads the builder): "Activate all" reached
        # before the page was shown builds the page instead of raising.
        self._pack_event_settings = {}
        se_sizer = wx.BoxSizer(wx.VERTICAL)
        self._typing_feedback = TypingFeedbackControls(self, self._sound_events_page, se_sizer)

        self._sound_pack_label = wx.StaticText(
            self._sound_events_page, label=i18n.t("sound_pack_label")
        )
        se_sizer.Add(self._sound_pack_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._sound_pack_combo = TypeAheadComboBox(self._sound_events_page, style=wx.CB_READONLY)
        se_sizer.Add(self._sound_pack_combo, 0, wx.EXPAND | wx.ALL, 8)

        import_btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self._import_folder_btn = wx.Button(
            self._sound_events_page, label=i18n.t("import_sound_pack_folder_button")
        )
        self._import_zip_btn = wx.Button(
            self._sound_events_page, label=i18n.t("import_sound_pack_zip_button")
        )
        import_btn_sizer.Add(self._import_folder_btn, 0, wx.RIGHT, 8)
        import_btn_sizer.Add(self._import_zip_btn, 0, 0, 0)
        se_sizer.Add(import_btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._sound_events_list_label = wx.StaticText(
            self._sound_events_page, label=i18n.t("sound_events_list_label")
        )
        se_sizer.Add(self._sound_events_list_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)

        # A plain wx.ListBox, not wx.CheckListBox: NVDA does not reliably
        # expose CheckListBox items' checked state or checkbox role on
        # Windows, so each item's on/off state is spelled out in its own
        # label instead (", Ativado"/", Desativado") — Enter/Space toggles
        # it. See _sound_event_label()/_toggle_current_sound_event().
        self._sound_events_list = TypeAheadListBox(self._sound_events_page)
        se_sizer.Add(self._sound_events_list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        self._sound_event_path_label = wx.StaticText(
            self._sound_events_page, label=i18n.t("sound_event_path_label")
        )
        se_sizer.Add(self._sound_event_path_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._sound_event_path_field = wx.TextCtrl(self._sound_events_page, style=wx.TE_DONTWRAP)
        se_sizer.Add(self._sound_event_path_field, 0, wx.EXPAND | wx.ALL, 8)
        self._sound_event_files = SoundEventFiles(self, self._sound_events_page, se_sizer)

        se_btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self._activate_all_btn = wx.Button(
            self._sound_events_page, label=i18n.t("activate_all_sounds")
        )
        self._deactivate_all_btn = wx.Button(
            self._sound_events_page, label=i18n.t("deactivate_all_sounds")
        )
        se_btn_row.Add(self._activate_all_btn, 0, wx.RIGHT, 6)
        se_btn_row.Add(self._deactivate_all_btn, 0)
        se_sizer.Add(se_btn_row, 0, wx.ALL, 8)

        # Opt-in old WhatsApp sounds (2016): replaces the mapped events with
        # the classic files from the default pack (core/sound_system.py
        # CLASSIC_EVENT_FILES). A WhatsApp-only sound install (the marker
        # core/sound_selection reads) prunes those files, so there the
        # checkbox is disabled with the reason next to it instead of
        # silently doing nothing. The stored setting is left untouched
        # either way, so it applies again as-is if the full set comes back.
        self._classic_sounds_cb = wx.CheckBox(
            self._sound_events_page, label=i18n.t("sound_classic_2016_label")
        )
        se_sizer.Add(self._classic_sounds_cb, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self._classic_sounds_note = wx.StaticText(
            self._sound_events_page, label=i18n.t("sound_classic_2016_unavailable")
        )
        se_sizer.Add(self._classic_sounds_note, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        if current_mode(_outer_exe_dir()) == MODE_WHATSAPP:
            self._classic_sounds_cb.Disable()
            self._classic_sounds_cb.SetToolTip(i18n.t("sound_classic_2016_unavailable"))
        else:
            self._classic_sounds_note.Hide()
            self._classic_sounds_cb.Bind(wx.EVT_CHECKBOX, self._on_classic_sounds_toggle)


        self._sound_pack_combo.Bind(wx.EVT_COMBOBOX, self._on_sound_pack_selected)
        self._import_folder_btn.Bind(wx.EVT_BUTTON, self._on_import_sound_pack_folder)
        self._import_zip_btn.Bind(wx.EVT_BUTTON, self._on_import_sound_pack_zip)
        self._sound_events_list.Bind(wx.EVT_LISTBOX, self._on_sound_event_selected)
        self._sound_events_list.Bind(wx.EVT_KEY_DOWN, self._on_sound_event_list_key_down)
        self._sound_event_path_field.Bind(wx.EVT_TEXT, self._on_sound_event_path_changed)
        self._activate_all_btn.Bind(wx.EVT_BUTTON, lambda e: self._set_all_sound_events(True))
        self._deactivate_all_btn.Bind(wx.EVT_BUTTON, lambda e: self._set_all_sound_events(False))

        # ── Alert tones: the same page as the sound events ───────────────────
        alert_sizer = se_sizer

        self._alert_choice_keys = ["default", "custom"]
        alert_choice_labels = [i18n.t("alert_tone_default"), i18n.t("alert_tone_custom")]

        self._alert_private_label = wx.StaticText(
            self._alert_page, label=i18n.t("alert_tone_private_label")
        )
        alert_sizer.Add(self._alert_private_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._alert_private_combo = TypeAheadComboBox(
            self._alert_page, style=wx.CB_READONLY, choices=alert_choice_labels
        )
        alert_sizer.Add(self._alert_private_combo, 0, wx.EXPAND | wx.ALL, 8)

        self._alert_private_preview_btn = wx.Button(
            self._alert_page, label=i18n.t("preview_sound_play")
        )
        alert_sizer.Add(self._alert_private_preview_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._alert_private_custom_label = wx.StaticText(
            self._alert_page, label=i18n.t("alert_tone_custom_path_label")
        )
        alert_sizer.Add(self._alert_private_custom_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._alert_private_custom_field = wx.TextCtrl(self._alert_page, style=wx.TE_DONTWRAP)
        alert_sizer.Add(self._alert_private_custom_field, 0, wx.EXPAND | wx.ALL, 8)
        self._alert_private_browse_btn = wx.Button(
            self._alert_page, label=browse_label(i18n))
        alert_sizer.Add(self._alert_private_browse_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._alert_group_label = wx.StaticText(
            self._alert_page, label=i18n.t("alert_tone_group_label")
        )
        alert_sizer.Add(self._alert_group_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._alert_group_combo = TypeAheadComboBox(
            self._alert_page, style=wx.CB_READONLY, choices=alert_choice_labels
        )
        alert_sizer.Add(self._alert_group_combo, 0, wx.EXPAND | wx.ALL, 8)

        self._alert_group_preview_btn = wx.Button(
            self._alert_page, label=i18n.t("preview_sound_play")
        )
        alert_sizer.Add(self._alert_group_preview_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._alert_group_custom_label = wx.StaticText(
            self._alert_page, label=i18n.t("alert_tone_custom_path_label")
        )
        alert_sizer.Add(self._alert_group_custom_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._alert_group_custom_field = wx.TextCtrl(self._alert_page, style=wx.TE_DONTWRAP)
        alert_sizer.Add(self._alert_group_custom_field, 0, wx.EXPAND | wx.ALL, 8)
        self._alert_group_browse_btn = wx.Button(
            self._alert_page, label=browse_label(i18n))
        alert_sizer.Add(self._alert_group_browse_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._foreground_sound_choice = ForegroundSoundChoice(
            self, self._alert_page, alert_sizer,
            virtual_buffer=_virtual_buffer_selected(self),
        )

        self._sound_events_page.SetSizer(se_sizer)
        self._sound_events_page.finish()

        self._alert_private_combo.Bind(wx.EVT_COMBOBOX, self._on_alert_choice_changed)
        self._alert_group_combo.Bind(wx.EVT_COMBOBOX, self._on_alert_choice_changed)
        self._alert_private_custom_field.Bind(wx.EVT_TEXT, self._on_alert_custom_path_changed)
        self._alert_group_custom_field.Bind(wx.EVT_TEXT, self._on_alert_custom_path_changed)
        self._alert_private_browse_btn.Bind(
            wx.EVT_BUTTON, lambda e: self._browse_alert_tone(self._alert_private_custom_field))
        self._alert_group_browse_btn.Bind(
            wx.EVT_BUTTON, lambda e: self._browse_alert_tone(self._alert_group_custom_field))

        # Preview buttons — sharing a group so starting one stops the other.
        _alert_preview_group = self._sound_event_files.preview.group
        self._alert_private_preview = AlertPreviewController(
            self.main_window, self._alert_private_preview_btn,
            lambda: self._resolve_alert_preview_path("private"),
            group=_alert_preview_group,
        )
        self._alert_group_preview = AlertPreviewController(
            self.main_window, self._alert_group_preview_btn,
            lambda: self._resolve_alert_preview_path("group"),
            group=_alert_preview_group,
        )

    def _build_storage_controls(self):
        """The Storage page, with files and saving."""
        i18n = self.main_window.i18n
        storage_sizer = wx.BoxSizer(wx.VERTICAL)

        self._auto_download_media_check = wx.CheckBox(
            self._storage_page, label=i18n.t("auto_download_media_label")
        )
        storage_sizer.Add(self._auto_download_media_check, 0, wx.ALL, 8)
        self._auto_download_media_check.Bind(
            wx.EVT_CHECKBOX, self._on_auto_download_toggle
        )

        self._auto_download_types_label = wx.StaticText(
            self._storage_page,
            label=i18n.t("storage_auto_download_media_types_label"),
        )
        storage_sizer.Add(
            self._auto_download_types_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8
        )

        # wx.ListCtrl + EnableCheckBoxes, same as the group-media-types list a
        # few tabs over — see the comment there for why not wx.CheckListBox.
        #
        # Links are not offered: a link is a text message with no file behind
        # it, it never reaches the download path, and a checkbox that changes
        # nothing is worse than an absent one. AUTO_DOWNLOAD_MEDIA_TYPES is
        # derived from GROUP_MEDIA_TYPES so this stays in step with it.
        self._auto_download_types_list = wx.ListCtrl(
            self._storage_page, style=wx.LC_REPORT | wx.LC_SINGLE_SEL, size=(-1, 110)
        )
        self._auto_download_types_list.InsertColumn(
            0,
            i18n.t("storage_auto_download_media_types_label").replace("&", ""),
            width=360,
        )
        self._auto_download_types_list.EnableCheckBoxes(True)
        for _key in AUTO_DOWNLOAD_MEDIA_TYPES:
            self._auto_download_types_list.Append(
                (i18n.t(f"group_media_type_{_key}"),)
            )
        # First row selected, but no SetFocus() — opening this tab must not
        # yank the caret out of wherever the user was. Same convention as every
        # other list in this dialog.
        if self._auto_download_types_list.GetItemCount() > 0:
            self._auto_download_types_list.Focus(0)
            self._auto_download_types_list.Select(0)
        # Space does NOT toggle a wx.ListCtrl checkbox on wxMSW — the native
        # control treats it as a selection key and swallows it — so it is
        # handled explicitly, and Enter is bound too because every other list
        # in this app activates with Enter.
        self._auto_download_types_list.Bind(
            wx.EVT_KEY_DOWN, self._on_media_type_key_down
        )
        self._auto_download_types_list.Bind(
            wx.EVT_LIST_ITEM_ACTIVATED, self._on_auto_download_type_activated
        )
        storage_sizer.Add(
            self._auto_download_types_list, 0,
            wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8,
        )

        self._media_max_days_label = wx.StaticText(
            self._storage_page, label=i18n.t("media_max_days_label")
        )
        storage_sizer.Add(self._media_max_days_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._media_max_days_field = make_number_field(self._storage_page, *MEDIA_DAYS_RANGE, on_change=self._mark_dirty)
        storage_sizer.Add(self._media_max_days_field, 0, wx.EXPAND | wx.ALL, 8)

        self._media_max_mb_label = wx.StaticText(
            self._storage_page, label=i18n.t("media_max_mb_label")
        )
        storage_sizer.Add(self._media_max_mb_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._media_max_mb_field = make_number_field(self._storage_page, *MEDIA_MB_RANGE, on_change=self._mark_dirty)
        storage_sizer.Add(self._media_max_mb_field, 0, wx.EXPAND | wx.ALL, 8)

        # Off by default: it costs one media decode per downloaded video, and
        # a video that never states its duration simply reads as "vídeo" until
        # it is played, which already fills the gap for free (see
        # ConversationsPanel._learn_video_duration).
        self._probe_video_duration_check = wx.CheckBox(
            self._storage_page, label=i18n.t("probe_video_duration_on_download_label")
        )
        storage_sizer.Add(self._probe_video_duration_check, 0, wx.ALL, 8)

        # Off: expired temporary messages of groups are deleted (main_window/expired_messages.py).
        self._retain_group_temp_check = wx.CheckBox(
            self._storage_page, label=i18n.t("retain_group_temporary_messages_label")
        )
        storage_sizer.Add(self._retain_group_temp_check, 0, wx.ALL, 8)

        # Frees disk space by deleting downloaded media files of chosen
        # conversations; the messages stay (ui/dialogs/media_cleanup_dialog.py).
        self._media_cleanup_btn = wx.Button(
            self._storage_page, label=i18n.t("cleanup_open_button")
        )
        self._media_cleanup_btn.Bind(wx.EVT_BUTTON, self._on_media_cleanup)
        storage_sizer.Add(self._media_cleanup_btn, 0, wx.ALL, 8)
        self._storage_manager_btn = wx.Button(self._storage_page, label=i18n.t("storage_manager_open"))
        self._storage_manager_btn.Bind(wx.EVT_BUTTON, self._on_storage_manager)
        storage_sizer.Add(self._storage_manager_btn, 0, wx.ALL, 8)

        # The restore point of the WhatsApp login profile has its own window
        # (built further down, where its options are).
        self._profile_backup_btn = wx.Button(
            self._storage_page, label=i18n.t("tab_profile_backup")
        )
        if engines.uses_profile_backup(engines.loaded_engine(self.main_window)):
            storage_sizer.Add(self._profile_backup_btn, 0, wx.ALL, 8)
        else:
            self._profile_backup_btn.Hide()  # Neonize has no browser profile

        # Where saved files go and how a pasted audio file is sent belong with
        # the other storage options.
        files_sizer = storage_sizer

        # Radio group rather than a checkbox pair: the three answers are
        # mutually exclusive and none is "more of" another. This is only about
        # the folder the Explorer dialog opens on — nothing here saves without
        # asking. See core/save_location.py for why it is a setting at all.
        self._save_folder_radio = wx.RadioBox(
            self._files_page,
            label=i18n.t("save_folder_mode_label"),
            choices=[
                i18n.t("save_folder_mode_last"),
                i18n.t("save_folder_mode_downloads"),
                i18n.t("save_folder_mode_custom"),
            ],
            majorDimension=1,
            style=wx.RA_SPECIFY_COLS,
        )
        files_sizer.Add(self._save_folder_radio, 0, wx.EXPAND | wx.ALL, 8)

        self._save_folder_custom_label = wx.StaticText(
            self._files_page, label=i18n.t("save_folder_custom_label")
        )
        files_sizer.Add(
            self._save_folder_custom_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8
        )

        # Field and button on one row, with the field taking the slack: the
        # path is the long part and the button is a fixed word.
        custom_row = wx.BoxSizer(wx.HORIZONTAL)
        self._save_folder_custom_field = wx.TextCtrl(
            self._files_page, style=wx.TE_DONTWRAP
        )
        custom_row.Add(self._save_folder_custom_field, 1, wx.EXPAND | wx.RIGHT, 8)
        self._save_folder_browse_btn = wx.Button(
            self._files_page, label=i18n.t("save_folder_browse_btn")
        )
        custom_row.Add(self._save_folder_browse_btn, 0)
        files_sizer.Add(custom_row, 0, wx.EXPAND | wx.ALL, 8)

        self._save_folder_radio.Bind(
            wx.EVT_RADIOBOX, self._on_save_folder_mode_changed
        )
        self._save_folder_browse_btn.Bind(
            wx.EVT_BUTTON, self._on_browse_save_folder
        )

        self._storage_page.SetSizer(storage_sizer)
        self._storage_page.finish()
        self._profile_backup_btn.Bind(wx.EVT_BUTTON, lambda e: self._backup_dialog.open())

    def _build_audio_playback_controls(self):
        """The window of the Audio playback button."""
        i18n = self.main_window.i18n
        self._audio_page = wx.Panel(self._audio_dialog)
        audio_sizer = wx.BoxSizer(wx.VERTICAL)

        self._audio_speed_label = wx.StaticText(
            self._audio_page, label=i18n.t("audio_speed_label")
        )
        audio_sizer.Add(self._audio_speed_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)

        self._audio_speed_combo = TypeAheadComboBox(
            self._audio_page,
            style=wx.CB_READONLY,
            choices=[self._format_speed(s) for s in self._AUDIO_SPEED_STEPS],
        )
        audio_sizer.Add(self._audio_speed_combo, 0, wx.EXPAND | wx.ALL, 8)

        # On by default — the existing behaviour. Off means a received voice
        # note is never flagged "played" in the message list when playback
        # ends, which also removes the row rewrite that a screen reader
        # announces as a change on a message the user has usually already
        # moved off (the next voice note in a chain).
        self._mark_audio_played_check = wx.CheckBox(
            self._audio_page, label=i18n.t("audio_mark_played_in_list_label")
        )
        audio_sizer.Add(self._mark_audio_played_check, 0, wx.ALL, 8)

        self._auto_play_voice_in_sequence_cb = wx.CheckBox(
            self._audio_page, label=i18n.t("ui_auto_play_voice_in_sequence")
        )
        audio_sizer.Add(self._auto_play_voice_in_sequence_cb, 0, wx.ALL, 8)
        self._pause_voice_on_record_cb = wx.CheckBox(
            self._audio_page, label=i18n.t("ui_pause_voice_on_record")
        )
        audio_sizer.Add(self._pause_voice_on_record_cb, 0, wx.ALL, 8)

        # Moving to the next voice note while several play in a row.
        self._auto_focus_next_audio_cb = wx.CheckBox(
            self._audio_page, label=i18n.t("ui_auto_focus_next_audio")
        )
        audio_sizer.Add(self._auto_focus_next_audio_cb, 0, wx.ALL, 8)

        # The controls after the message list while media plays, each one Tab
        # stop fewer when hidden (core/playback_controls.py).
        self._hide_audio_speed_cb = wx.CheckBox(
            self._audio_page, label=i18n.t("audio_hide_speed_button")
        )
        audio_sizer.Add(self._hide_audio_speed_cb, 0, wx.ALL, 8)
        self._hide_audio_progress_cb = wx.CheckBox(
            self._audio_page, label=i18n.t("audio_hide_progress_bar")
        )
        audio_sizer.Add(self._hide_audio_progress_cb, 0, wx.ALL, 8)

        self._audio_page.SetSizer(audio_sizer)
        self._audio_dialog.set_body(self._audio_page)

    def _build_calls_controls(self):
        """The Calls page."""
        i18n = self.main_window.i18n
        calls_sizer = wx.BoxSizer(wx.VERTICAL)

        self._call_alerts_check = wx.CheckBox(
            self._calls_page, label=i18n.t("calls_alerts_enabled_label")
        )
        calls_sizer.Add(self._call_alerts_check, 0, wx.ALL, 8)

        self._call_popup_check = wx.CheckBox(
            self._calls_page, label=i18n.t("calls_popup_enabled_label")
        )
        calls_sizer.Add(self._call_popup_check, 0, wx.ALL, 8)

        # Said from the call-participants event (MainWindow.on_call_participants)
        self._call_joined_check = wx.CheckBox(
            self._calls_page, label=i18n.t("calls_announce_joined_label"))
        calls_sizer.Add(self._call_joined_check, 0, wx.ALL, 8)
        self._call_left_check = wx.CheckBox(
            self._calls_page, label=i18n.t("calls_announce_left_label"))
        calls_sizer.Add(self._call_left_check, 0, wx.ALL, 8)

        self._call_audio_settings_button = wx.Button(
            self._calls_page, label=i18n.t("calls_audio_settings_button")
        )
        calls_sizer.Add(self._call_audio_settings_button, 0, wx.ALL, 8)

        self._call_video_settings_button = wx.Button(
            self._calls_page, label=i18n.t("calls_video_settings_button")
        )
        calls_sizer.Add(self._call_video_settings_button, 0, wx.ALL, 8)
        self._call_translation_settings_button = wx.Button(
            self._calls_page, label=i18n.t("call_translation_options"))
        calls_sizer.Add(self._call_translation_settings_button, 0, wx.ALL, 8)
        self._call_translation_settings_button.Bind(wx.EVT_BUTTON, self._on_call_translation_settings)
        # The optional NetEq download (Neonize calls), in a window of its own.
        self._build_neteq_component_button(self._calls_page, calls_sizer)

        self._calls_page.SetSizer(calls_sizer)
        self._call_alerts_check.Bind(wx.EVT_CHECKBOX, self._on_call_alerts_toggle)
        # Bound to a local forwarder, not to self.main_window's own method:
        # every wxgui test in this file's suites stands a plain wx.Frame in for
        # MainWindow, so reaching for one of its methods while BUILDING the
        # dialog raised AttributeError in __init__ and left a half-constructed
        # dialog behind. 155 tests failed on that, most of them only as
        # cascade — once enough part-built dialogs leak, wx starts answering
        # "Failed to create dialog. Incorrect DLGTEMPLATE?" to everything, and
        # the real cause is buried a thousand log lines up.
        self._call_audio_settings_button.Bind(
            wx.EVT_BUTTON, self._on_call_audio_settings
        )
        self._call_video_settings_button.Bind(
            wx.EVT_BUTTON, self._on_call_video_settings
        )

    def _build_backup_controls(self):
        """The window of the Profile backup button."""
        i18n = self.main_window.i18n
        self._profile_backup_page = wx.Panel(self._backup_dialog)
        backup_sizer = wx.BoxSizer(wx.VERTICAL)

        # Off by default: no restore point at all, for someone who would rather
        # re-pair after a broken profile than give its copy 1-2 GB of disk.
        # First on the tab because it decides whether the rest means anything.
        self._no_profile_snapshots_check = wx.CheckBox(
            self._profile_backup_page, label=i18n.t("profile_backup_disabled_label")
        )
        backup_sizer.Add(self._no_profile_snapshots_check, 0, wx.ALL, 8)

        self._close_snapshot_hours_label = wx.StaticText(
            self._profile_backup_page, label=i18n.t("profile_backup_close_hours_label")
        )
        backup_sizer.Add(self._close_snapshot_hours_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._close_snapshot_hours_field = make_number_field(
            self._profile_backup_page, CLOSE_HOURS_MINIMUM, BACKUP_HOURS_MAXIMUM, on_change=self._mark_dirty)
        backup_sizer.Add(self._close_snapshot_hours_field, 0, wx.EXPAND | wx.ALL, 8)

        # A live profile cannot be copied, so this closes the session for the
        # copy: a short disconnection each time, off by default.
        self._live_snapshot_check = wx.CheckBox(
            self._profile_backup_page, label=i18n.t("profile_backup_live_label")
        )
        backup_sizer.Add(self._live_snapshot_check, 0, wx.ALL, 8)

        self._live_snapshot_hours_label = wx.StaticText(
            self._profile_backup_page, label=i18n.t("profile_backup_live_hours_label")
        )
        backup_sizer.Add(self._live_snapshot_hours_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._live_snapshot_hours_field = make_number_field(
            self._profile_backup_page, LIVE_HOURS_MINIMUM, BACKUP_HOURS_MAXIMUM, on_change=self._mark_dirty)
        backup_sizer.Add(self._live_snapshot_hours_field, 0, wx.EXPAND | wx.ALL, 8)

        self._live_snapshot_confirm_check = wx.CheckBox(
            self._profile_backup_page, label=i18n.t("profile_backup_live_confirm_label")
        )
        backup_sizer.Add(self._live_snapshot_confirm_check, 0, wx.ALL, 8)

        self._profile_backup_page.SetSizer(backup_sizer)
        self._backup_dialog.set_body(self._profile_backup_page)
        self._live_snapshot_check.Bind(wx.EVT_CHECKBOX, self._on_live_snapshot_toggle)
        self._no_profile_snapshots_check.Bind(wx.EVT_CHECKBOX, self._on_live_snapshot_toggle)

    def _build_reactions_controls(self):
        """The window of the Reactions button."""
        i18n = self.main_window.i18n
        self._reactions_page = wx.Panel(self._reactions_dialog)
        reactions_sizer = wx.BoxSizer(wx.VERTICAL)

        self._fixed_quick_reactions_cb = wx.CheckBox(
            self._reactions_page, label=i18n.t("reactions_fixed_label")
        )
        reactions_sizer.Add(self._fixed_quick_reactions_cb, 0, wx.ALL, 8)

        # Issue 1196: a received reaction also gets a row of its own.
        self._reaction_rows_cb = wx.CheckBox(
            self._reactions_page, label=i18n.t("ui_reaction_rows_label")
        )
        reactions_sizer.Add(self._reaction_rows_cb, 0, wx.ALL, 8)

        # The label right before the list is the list's accessible name, so
        # it carries the instruction: NVDA reads it on arriving by Tab, which
        # is how the user learns that Enter opens the emoji picker.
        self._quick_reaction_slots_label = wx.StaticText(
            self._reactions_page, label=i18n.t("reactions_slots_label")
        )
        reactions_sizer.Add(
            self._quick_reaction_slots_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8
        )
        self._quick_reaction_slots_list = wx.ListCtrl(
            self._reactions_page, style=wx.LC_REPORT | wx.LC_SINGLE_SEL, size=(-1, 230)
        )
        self._quick_reaction_slots_list.InsertColumn(
            0, i18n.t("reactions_slots_column").replace("&", ""), width=360
        )
        self._quick_reaction_slots = list(DEFAULT_QUICK_REACTIONS)
        self._fill_quick_reaction_slots()
        # Same "never open on nothing selected" convention as the group media
        # list; Focus/Select only, the keyboard caret stays where it is.
        self._quick_reaction_slots_list.Focus(0)
        self._quick_reaction_slots_list.Select(0)
        self._quick_reaction_slots_list.Bind(
            wx.EVT_LIST_ITEM_ACTIVATED, self._on_quick_reaction_slot_activated
        )
        reactions_sizer.Add(
            self._quick_reaction_slots_list, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8
        )

        self._reset_quick_reactions_btn = wx.Button(
            self._reactions_page, label=i18n.t("reactions_reset_button")
        )
        self._reset_quick_reactions_btn.Bind(wx.EVT_BUTTON, self._on_reset_quick_reactions)
        reactions_sizer.Add(self._reset_quick_reactions_btn, 0, wx.ALL, 8)

        self._reactions_page.SetSizer(reactions_sizer)
        self._reactions_dialog.set_body(self._reactions_page)
        self._fixed_quick_reactions_cb.Bind(
            wx.EVT_CHECKBOX, self._on_fixed_quick_reactions_toggle
        )

    def _build_chat_lock_controls(self):
        """The window of the Locked chats button."""
        i18n = self.main_window.i18n
        self._chat_lock_page = wx.Panel(self._chat_lock_dialog)
        chat_lock_sizer = wx.BoxSizer(wx.VERTICAL)
        self._chat_lock_intro = wx.StaticText(
            self._chat_lock_page,
            label=i18n.t("chat_lock_settings_intro"),
        )
        chat_lock_sizer.Add(
            self._chat_lock_intro, 0, wx.EXPAND | wx.ALL, 8
        )
        self._chat_lock_unlock_btn = wx.Button(
            self._chat_lock_page,
            label=i18n.t("chat_lock_settings_unlock"),
        )
        self._chat_lock_unlock_btn.Bind(
            wx.EVT_BUTTON, self._on_chat_lock_settings_unlock
        )
        chat_lock_sizer.Add(self._chat_lock_unlock_btn, 0, wx.ALL, 8)

        self._chat_lock_show_navigation_check = wx.CheckBox(
            self._chat_lock_page,
            label=i18n.t("chat_lock_show_navigation"),
        )
        self._chat_lock_show_navigation_check.Bind(
            wx.EVT_CHECKBOX, self._on_chat_lock_policy_changed
        )
        chat_lock_sizer.Add(
            self._chat_lock_show_navigation_check, 0, wx.ALL, 8
        )

        self._chat_lock_timeout_label = wx.StaticText(
            self._chat_lock_page,
            label=i18n.t("chat_lock_timeout_label"),
        )
        chat_lock_sizer.Add(
            self._chat_lock_timeout_label,
            0, wx.LEFT | wx.TOP | wx.RIGHT, 8,
        )
        self._chat_lock_timeout_choice = TypeAheadChoice(
            self._chat_lock_page,
            choices=self._chat_lock_timeout_labels(),
        )
        self._chat_lock_timeout_choice.SetName(
            i18n.t("chat_lock_timeout_label")
        )
        self._chat_lock_timeout_choice.Bind(
            wx.EVT_CHOICE, self._on_chat_lock_policy_changed
        )
        chat_lock_sizer.Add(
            self._chat_lock_timeout_choice,
            0, wx.EXPAND | wx.ALL, 8,
        )

        self._chat_lock_change_pin_btn = wx.Button(
            self._chat_lock_page, label=i18n.t("chat_lock_change_pin")
        )
        self._chat_lock_change_pin_btn.Bind(
            wx.EVT_BUTTON, self._on_chat_lock_change_pin
        )
        chat_lock_sizer.Add(self._chat_lock_change_pin_btn, 0, wx.ALL, 8)

        self._chat_lock_change_reveal_btn = wx.Button(
            self._chat_lock_page, label=i18n.t("chat_lock_settings")
        )
        self._chat_lock_change_reveal_btn.Bind(
            wx.EVT_BUTTON, self._on_chat_lock_change_reveal
        )
        chat_lock_sizer.Add(self._chat_lock_change_reveal_btn, 0, wx.ALL, 8)

        self._chat_lock_page.SetSizer(chat_lock_sizer)
        self._chat_lock_dialog.set_body(self._chat_lock_page)

    def _build_messages_controls(self):
        """The window of the Messages button."""
        i18n = self.main_window.i18n
        self._messages_page = ScrollingPage(self._messages_dialog)
        messages_sizer = wx.BoxSizer(wx.VERTICAL)

        # Both labels are kept on self: they name the edit fields below them
        # for the screen reader, and an inline StaticText stayed in the
        # previous language after Apply (reported live, English -> pt-BR).
        self._messages_page_size_label = wx.StaticText(
            self._messages_page, label=i18n.t("ui_messages_page_size_label")
        )
        messages_sizer.Add(self._messages_page_size_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._messages_page_size_field = make_number_field(
            self._messages_page, 1, MAX_MESSAGES_PAGE_SIZE, 200, on_change=self._mark_dirty)
        messages_sizer.Add(self._messages_page_size_field, 0, wx.EXPAND | wx.ALL, 8)

        self._page_jump_size_label = wx.StaticText(
            self._messages_page, label=i18n.t("ui_page_jump_size_label")
        )
        messages_sizer.Add(self._page_jump_size_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._page_jump_size_field = make_number_field(
            self._messages_page, 1, PAGE_JUMP_MAXIMUM, 15, on_change=self._mark_dirty)
        messages_sizer.Add(self._page_jump_size_field, 0, wx.EXPAND | wx.ALL, 8)

        self._msg_list_mode_box = wx.StaticBox(
            self._messages_page, label=i18n.t("ui_message_list_mode_label")
        )
        msg_list_mode_sizer = wx.StaticBoxSizer(self._msg_list_mode_box, wx.VERTICAL)

        self._msg_list_mode_classic_rb = wx.RadioButton(
            self._messages_page,
            label=i18n.t("ui_message_list_mode_classic"),
            style=wx.RB_GROUP,
        )
        msg_list_mode_sizer.Add(self._msg_list_mode_classic_rb, 0, wx.LEFT | wx.TOP, 5)

        self._msg_list_mode_listbox_rb = wx.RadioButton(
            self._messages_page, label=i18n.t("ui_message_list_mode_listbox")
        )
        msg_list_mode_sizer.Add(
            self._msg_list_mode_listbox_rb, 0, wx.LEFT | wx.TOP, 5
        )

        self._show_listbox_count_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_show_listbox_item_count")
        )
        msg_list_mode_sizer.Add(
            self._show_listbox_count_cb, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 5
        )
        self._msg_list_mode_classic_rb.Bind(
            wx.EVT_RADIOBUTTON, self._on_message_list_mode_toggle
        )
        self._msg_list_mode_listbox_rb.Bind(
            wx.EVT_RADIOBUTTON, self._on_message_list_mode_toggle
        )

        messages_sizer.Add(msg_list_mode_sizer, 0, wx.EXPAND | wx.ALL, 8)

        # The temporary "X is typing..." last row of the messages list
        # (ui/conversation_panel/typing_row.py). Read on every presence
        # update; Apply refreshes the open conversation at once.
        self._show_typing_row_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_show_typing_row")
        )
        messages_sizer.Add(self._show_typing_row_cb, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        # Off (default): messages arriving in the open chat pile up in the
        # unread separator. On: read on arrival, no separator
        # (ui/conversation_panel/list_refresh.py _is_read_on_arrival).
        self._read_on_arrival_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_read_on_arrival_when_focused")
        )
        messages_sizer.Add(self._read_on_arrival_cb, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        # Off (default): Up/Down in the message field move by paragraph. On:
        # by visual line. Read when the panel is built (restart; issue 1083).
        self._message_field_wrap_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_message_field_wrap")
        )
        messages_sizer.Add(self._message_field_wrap_cb, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)


        self._self_ref_box = wx.StaticBox(
            self._messages_page, label=i18n.t("ui_self_reference_label")
        )
        self_ref_sizer = wx.StaticBoxSizer(self._self_ref_box, wx.VERTICAL)

        self._self_ref_eu_rb = wx.RadioButton(
            self._messages_page, label=i18n.t("ui_self_reference_eu_option"), style=wx.RB_GROUP
        )
        self_ref_sizer.Add(self._self_ref_eu_rb, 0, wx.LEFT | wx.TOP, 5)

        self._self_ref_voce_rb = wx.RadioButton(
            self._messages_page, label=i18n.t("ui_self_reference_voce_option")
        )
        self_ref_sizer.Add(self._self_ref_voce_rb, 0, wx.LEFT | wx.TOP, 5)

        self._self_ref_other_rb = wx.RadioButton(
            self._messages_page, label=i18n.t("ui_self_reference_other")
        )
        self_ref_sizer.Add(self._self_ref_other_rb, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 5)

        self._self_ref_custom_label = wx.StaticText(
            self._messages_page, label=i18n.t("ui_self_reference_custom_label")
        )
        self_ref_sizer.Add(
            self._self_ref_custom_label, 0, wx.LEFT | wx.RIGHT, 8
        )
        self._self_ref_custom_field = wx.TextCtrl(self._messages_page, style=wx.TE_DONTWRAP)
        self_ref_sizer.Add(
            self._self_ref_custom_field, 0, wx.EXPAND | wx.ALL, 8
        )

        # Drops only the sender prefix of my own message rows
        # (ui/conversation_panel/own_sender.py); the word above stays in use
        # for reactions, mentions and quoted replies.
        self._hide_own_sender_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_hide_own_sender_in_message_list")
        )
        self_ref_sizer.Add(self._hide_own_sender_cb, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self._hide_unnamed_sender_numbers_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_hide_unnamed_sender_numbers")
        )
        self._hide_unnamed_sender_numbers_cb.SetHelpText(
            i18n.t("ui_hide_unnamed_sender_numbers_help")
        )
        self_ref_sizer.Add(self._hide_unnamed_sender_numbers_cb, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        for rb in (self._self_ref_eu_rb, self._self_ref_voce_rb, self._self_ref_other_rb):
            rb.Bind(wx.EVT_RADIOBUTTON, self._on_self_reference_toggle)

        messages_sizer.Add(self_ref_sizer, 0, wx.EXPAND | wx.ALL, 8)

        self._preserve_typed_caption_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_preserve_typed_text_as_caption")
        )
        messages_sizer.Add(
            self._preserve_typed_caption_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._show_yesterday_label_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_show_yesterday_label")
        )
        messages_sizer.Add(
            self._show_yesterday_label_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._show_link_previews_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_show_link_previews_label")
        )
        messages_sizer.Add(
            self._show_link_previews_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        # Where a link preview is read and how much of it (issue 1161;
        # core/link_preview_reading.py). One drop-down for both options: this
        # window has no Alt letters left for a second caption in every language.
        self._link_preview_style_label = wx.StaticText(
            self._messages_page, label=i18n.t("ui_link_preview_style_label")
        )
        messages_sizer.Add(self._link_preview_style_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self._link_preview_style_choice = TypeAheadChoice(
            self._messages_page, choices=self._link_preview_style_items()
        )
        self._link_preview_style_choice.SetSelection(0)
        messages_sizer.Add(self._link_preview_style_choice, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._forwarded_prefix_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_forwarded_prefix_label")
        )
        messages_sizer.Add(
            self._forwarded_prefix_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._starred_prefix_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_starred_prefix_label")
        )
        messages_sizer.Add(
            self._starred_prefix_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        # How the box of the delete confirmations starts; the confirmation
        # itself still lets each delete decide.
        self._delete_media_default_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_delete_media_default_label")
        )
        messages_sizer.Add(
            self._delete_media_default_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._forward_keep_link_preview_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_forward_keep_link_preview_label")
        )
        messages_sizer.Add(
            self._forward_keep_link_preview_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._conversation_video_media_viewer_dialog_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_conversation_video_media_viewer_dialog_label")
        )
        messages_sizer.Add(
            self._conversation_video_media_viewer_dialog_cb, 0,
            wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._status_media_viewer_dialog_cb = wx.CheckBox(
            self._messages_page, label=i18n.t("ui_status_media_viewer_dialog_label")
        )
        messages_sizer.Add(
            self._status_media_viewer_dialog_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._group_media_types_label = wx.StaticText(
            self._messages_page, label=i18n.t("ui_group_media_default_types_label")
        )
        messages_sizer.Add(self._group_media_types_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)

        # wx.ListCtrl + EnableCheckBoxes - the same widget the reaction picker
        # uses, deliberately NOT wx.CheckListBox. NVDA does not reliably expose
        # a CheckListBox item's checked state or checkbox role on Windows,
        # which is why the sound-events list a few tabs over spells its state
        # out in the item text instead (see _sound_event_label). A ListCtrl's
        # own checkboxes do carry the role, so the state is readable without
        # that workaround.
        self._group_media_types_list = wx.ListCtrl(
            self._messages_page, style=wx.LC_REPORT | wx.LC_SINGLE_SEL, size=(-1, 110)
        )
        self._group_media_types_list.InsertColumn(
            0, i18n.t("ui_group_media_default_types_label").replace("&", ""), width=360
        )
        self._group_media_types_list.EnableCheckBoxes(True)
        for _key in GROUP_MEDIA_TYPES:
            self._group_media_types_list.Append((i18n.t(f"group_media_type_{_key}"),))
        # Start on the first row. Select/Focus move the item cursor inside the
        # control and nothing else — SetFocus() is deliberately NOT called, so
        # opening this tab does not yank the keyboard caret out of wherever the
        # user was. Without it the list sits with nothing selected: Enter and
        # Space have no row to toggle, and a screen reader arriving by Tab
        # announces an empty selection instead of the first media type. Same
        # convention the conversation list and the group data dialog's own
        # lists follow.
        if self._group_media_types_list.GetItemCount() > 0:
            self._group_media_types_list.Focus(0)
            self._group_media_types_list.Select(0)
        # Space is the ListCtrl's native toggle; Enter is bound as well because
        # every other list in this app activates with Enter, and the user should
        # not have to know which of the two a given list wants.
        # Space does NOT toggle a wx.ListCtrl checkbox on wxMSW — the
        # native control treats it as a selection key and swallows it, so
        # the box only ever moved with Enter. Handled explicitly here.
        self._group_media_types_list.Bind(wx.EVT_KEY_DOWN, self._on_media_type_key_down)
        self._group_media_types_list.Bind(
            wx.EVT_LIST_ITEM_ACTIVATED, self._on_group_media_type_activated
        )
        messages_sizer.Add(
            self._group_media_types_list, 0,
            wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8,
        )

        self._messages_page.SetSizer(messages_sizer)
        self._messages_page.finish()
        self._messages_dialog.set_body(self._messages_page)

    def _build_chats_controls(self):
        """The window of the Conversations button."""
        i18n = self.main_window.i18n
        self._chats_page = ScrollingPage(self._chats_dialog)
        chats_sizer = wx.BoxSizer(wx.VERTICAL)

        # Wrap radio buttons in a StaticBox so NVDA reads the group label when
        # the user tabs into them.
        self._focus_box = wx.StaticBox(self._chats_page, label=i18n.t("ui_focus_label"))
        focus_sizer = wx.StaticBoxSizer(self._focus_box, wx.VERTICAL)

        self._focus_message_field_rb = wx.RadioButton(
            self._chats_page, label=i18n.t("ui_focus_message_field"), style=wx.RB_GROUP
        )
        focus_sizer.Add(self._focus_message_field_rb, 0, wx.LEFT | wx.TOP, 5)

        self._focus_unread_or_last_rb = wx.RadioButton(
            self._chats_page, label=i18n.t("ui_focus_unread_or_last")
        )
        focus_sizer.Add(self._focus_unread_or_last_rb, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 5)

        chats_sizer.Add(focus_sizer, 0, wx.EXPAND | wx.ALL, 8)
        # Which row of the messages list an opened conversation lands on.
        self._build_open_position_options(self._chats_page, chats_sizer)
        # Bookmarks (Ctrl/Alt+Shift+digit) that go away after their first jump.
        self._build_bookmark_removal_options(self._chats_page, chats_sizer)

        self._show_delivery_status_cb = wx.CheckBox(
            self._chats_page, label=i18n.t("ui_show_delivery_status_in_chat_list")
        )
        chats_sizer.Add(self._show_delivery_status_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)

        # On (default): a community opened from the chat list shows its groups
        # in the Communities panel (conversation_navigation.py).
        self._open_communities_in_panel_cb = wx.CheckBox(
            self._chats_page, label=i18n.t("ui_open_communities_in_panel")
        )
        chats_sizer.Add(self._open_communities_in_panel_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)

        self._mark_unsaved_contacts_cb = wx.CheckBox(
            self._chats_page, label=i18n.t("ui_mark_unsaved_contacts")
        )
        chats_sizer.Add(self._mark_unsaved_contacts_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)

        self._keep_pinned_order_cb = wx.CheckBox(
            self._chats_page, label=i18n.t("ui_keep_pinned_chat_order")
        )
        chats_sizer.Add(self._keep_pinned_order_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)

        self._show_channels_cb = wx.CheckBox(
            self._chats_page, label=i18n.t("ui_show_channels_in_chat_list")
        )
        chats_sizer.Add(self._show_channels_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)

        # What happens to what was typed and not sent when the conversation is
        # left (core/message_drafts.py MODES, in this order).
        self._message_draft_radio = wx.RadioBox(
            self._chats_page,
            label=i18n.t("ui_message_draft_label"),
            choices=[
                i18n.t("ui_message_draft_keep_in_field"),
                i18n.t("ui_message_draft_per_conversation"),
                i18n.t("ui_message_draft_discard"),
            ],
            majorDimension=1,
            style=wx.RA_SPECIFY_COLS,
        )
        chats_sizer.Add(self._message_draft_radio, 0, wx.EXPAND | wx.ALL, 8)

        # Keep the per-conversation drafts, encrypted, across restarts
        # (core/message_drafts.py persist_enabled()).
        self._persist_message_drafts_cb = wx.CheckBox(
            self._chats_page, label=i18n.t("ui_persist_message_drafts")
        )
        chats_sizer.Add(self._persist_message_drafts_cb, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._bulk_action_shortcuts_cb = wx.CheckBox(
            self._chats_page, label=i18n.t("ui_bulk_action_shortcuts")
        )
        chats_sizer.Add(
            self._bulk_action_shortcuts_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._space_selects_cb = wx.CheckBox(
            self._chats_page, label=i18n.t("ui_space_selects_in_selection_mode")
        )
        chats_sizer.Add(
            self._space_selects_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._escape_clears_selection_cb = wx.CheckBox(
            self._chats_page, label=i18n.t("ui_escape_clears_selection")
        )
        chats_sizer.Add(
            self._escape_clears_selection_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._escape_clears_filters_cb = wx.CheckBox(
            self._chats_page, label=i18n.t("ui_escape_clears_filters")
        )
        chats_sizer.Add(
            self._escape_clears_filters_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._escape_clears_message_search_cb = wx.CheckBox(
            self._chats_page, label=i18n.t("ui_escape_clears_message_search")
        )
        chats_sizer.Add(
            self._escape_clears_message_search_cb, 0,
            wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._keep_search_after_open_cb = wx.CheckBox(
            self._chats_page, label=i18n.t("ui_keep_search_after_open")
        )
        chats_sizer.Add(
            self._keep_search_after_open_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._selected_announce_box = wx.StaticBox(
            self._chats_page, label=i18n.t("ui_selected_announce_position_label")
        )
        selected_announce_sizer = wx.StaticBoxSizer(self._selected_announce_box, wx.VERTICAL)

        self._selected_announce_start_rb = wx.RadioButton(
            self._chats_page,
            label=i18n.t("ui_selected_announce_position_start"),
            style=wx.RB_GROUP,
        )
        selected_announce_sizer.Add(self._selected_announce_start_rb, 0, wx.LEFT | wx.TOP, 5)

        self._selected_announce_end_rb = wx.RadioButton(
            self._chats_page, label=i18n.t("ui_selected_announce_position_end")
        )
        selected_announce_sizer.Add(
            self._selected_announce_end_rb, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 5
        )

        chats_sizer.Add(selected_announce_sizer, 0, wx.EXPAND | wx.ALL, 8)

        # Where a chat row says how many new messages it has (issue 684,
        # core/chat_row_text.py): after the name, as always, or before it.
        self._unread_position_box = wx.StaticBox(
            self._chats_page, label=i18n.t("ui_unread_position_label")
        )
        unread_position_sizer = wx.StaticBoxSizer(self._unread_position_box, wx.VERTICAL)
        self._unread_position_after_rb = wx.RadioButton(
            self._chats_page, label=i18n.t("ui_unread_position_after"), style=wx.RB_GROUP,
        )
        unread_position_sizer.Add(self._unread_position_after_rb, 0, wx.LEFT | wx.TOP, 5)
        self._unread_position_before_rb = wx.RadioButton(
            self._chats_page, label=i18n.t("ui_unread_position_before")
        )
        unread_position_sizer.Add(
            self._unread_position_before_rb, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 5
        )
        chats_sizer.Add(unread_position_sizer, 0, wx.EXPAND | wx.ALL, 8)

        # The vault's settings, one level down: a button in this window.
        # A key of its own: "locked_chats" also names the vault's list, where
        # an Alt key would be read out.
        self._chat_lock_btn = wx.Button(self._chats_page, label=i18n.t("chat_lock_settings_button"))
        self._chat_lock_btn.Show(self._chat_lock_tab_shown)
        chats_sizer.Add(self._chat_lock_btn, 0, wx.ALL, 8)
        self._chat_lock_btn.Bind(wx.EVT_BUTTON, lambda e: self._chat_lock_dialog.open())
        self._chats_page.SetSizer(chats_sizer)
        self._chats_page.finish()
        self._chats_dialog.set_body(self._chats_page)

    def _build_confirmations_controls(self):
        """The window of the Confirmations button."""
        i18n = self.main_window.i18n
        self._confirmations_page = wx.Panel(self._confirmations_dialog)
        confirm_sizer = wx.BoxSizer(wx.VERTICAL)

        # Mirrors user_interface.confirm_mark_all_read, the same key the
        # "don't show again" checkbox of that confirmation clears — this is
        # the way back after ticking it.
        self._confirm_mark_all_read_cb = wx.CheckBox(
            self._confirmations_page, label=i18n.t("ui_confirm_mark_all_read")
        )
        confirm_sizer.Add(
            self._confirm_mark_all_read_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        # Same arrangement for clearing and deleting chats.
        self._confirm_clear_chat_cb = wx.CheckBox(
            self._confirmations_page, label=i18n.t("ui_confirm_clear_chat")
        )
        confirm_sizer.Add(
            self._confirm_clear_chat_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )
        self._confirm_delete_chat_cb = wx.CheckBox(
            self._confirmations_page, label=i18n.t("ui_confirm_delete_chat")
        )
        confirm_sizer.Add(
            self._confirm_delete_chat_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._confirm_archive_chat_cb = wx.CheckBox(
            self._confirmations_page, label=i18n.t("ui_confirm_archive_chat")
        )
        confirm_sizer.Add(
            self._confirm_archive_chat_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        # Off: a message that can only be deleted for me is deleted at once,
        # with no dialog (issue #1045).
        self._confirm_delete_message_cb = wx.CheckBox(
            self._confirmations_page, label=i18n.t("ui_confirm_delete_message")
        )
        confirm_sizer.Add(
            self._confirm_delete_message_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        # Same arrangement for F5 and Shift+F5: each mirrors the key its
        # confirmation's "don't show again" box clears.
        self._confirm_resync_all_cb = wx.CheckBox(
            self._confirmations_page, label=i18n.t("ui_confirm_resync_all")
        )
        confirm_sizer.Add(
            self._confirm_resync_all_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )
        self._confirm_resync_conversation_cb = wx.CheckBox(
            self._confirmations_page, label=i18n.t("ui_confirm_resync_conversation")
        )
        confirm_sizer.Add(
            self._confirm_resync_conversation_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )
        self._warn_system_audio_cb = wx.CheckBox(
            self._confirmations_page, label=i18n.t("ui_warn_system_audio_recording")
        )
        confirm_sizer.Add(
            self._warn_system_audio_cb, 0, wx.LEFT | wx.TOP | wx.RIGHT | wx.BOTTOM, 8
        )

        self._confirmations_page.SetSizer(confirm_sizer)
        self._confirmations_dialog.set_body(self._confirmations_page)

    def _build_ai_controls(self):
        """The AI page, inside the panel that held its place."""
        sizer = wx.BoxSizer(wx.VERTICAL)
        self._ai_page = AISettingsPage(self._ai_holder, self.main_window, on_change=self._mark_dirty)
        # Turning the online automatic transcription on asks to turn the
        # local one off, whichever of the two pages was built first.
        self._ai_page.confirm_replaces_local = self._confirm_online_replaces_local
        sizer.Add(self._ai_page, 1, wx.EXPAND)
        self._ai_holder.SetSizer(sizer)

    def _build_transcription_controls(self):
        """The Transcription page, with its windows."""
        sizer = wx.BoxSizer(wx.VERTICAL)
        self._transcription_page = self._build_transcription_page(self._transcription_holder)
        sizer.Add(self._transcription_page, 1, wx.EXPAND)
        self._transcription_holder.SetSizer(sizer)
        self._register_transcription_windows()

    def _build_whatsapp_controls(self):
        """The WhatsApp page: a button for each window."""
        i18n = self.main_window.i18n
        whatsapp_sizer = wx.BoxSizer(wx.VERTICAL)
        self._whatsapp_page.SetSizer(whatsapp_sizer)
        self._whatsapp_privacy_btn = wx.Button(
            self._whatsapp_page, label=i18n.t("wa_settings_tab_privacy"))
        self._whatsapp_profile_btn = wx.Button(
            self._whatsapp_page, label=i18n.t("wa_settings_tab_profile"))
        whatsapp_sizer.Add(self._whatsapp_privacy_btn, 0, wx.ALL, 8)
        whatsapp_sizer.Add(self._whatsapp_profile_btn, 0, wx.ALL, 8)
        self._whatsapp_privacy_btn.Bind(
            wx.EVT_BUTTON, lambda e: self._whatsapp_privacy_dialog.open())
        self._whatsapp_profile_btn.Bind(
            wx.EVT_BUTTON, lambda e: self._whatsapp_profile_dialog.open())

    def _build_whatsapp_privacy_controls(self):
        """The window of the Privacy button."""
        from ui.dialogs.whatsapp_privacy_panel import WhatsAppPrivacyPanel
        self._whatsapp_privacy_panel = WhatsAppPrivacyPanel(
            self._whatsapp_privacy_dialog, self.main_window)
        self._whatsapp_privacy_dialog.set_body(self._whatsapp_privacy_panel)

    def _build_whatsapp_profile_controls(self):
        """The window of the Profile button."""
        from ui.dialogs.whatsapp_profile_panel import WhatsAppProfilePanel
        self._whatsapp_profile_panel = WhatsAppProfilePanel(
            self._whatsapp_profile_dialog, self.main_window)
        self._whatsapp_profile_dialog.set_body(self._whatsapp_profile_panel)


    # ── Install-wide settings ────────────────────────────────────────────────
    # The dialog's one way to the shared file, and the controls whose keys are
    # install-wide (app_settings._GENERAL_GLOBAL / _CONNECTION_GLOBAL): loaded
    # and written back together, each only when changed here.

    def _install_wide_settings(self):
        """This window's install-wide settings object, or None.

        The one place in this dialog that reaches for it; the transcription
        tab and the account-switch behaviour both go through here.

        **`_app_settings`, with the underscore** — that is the attribute
        `MainWindow._apply_global_settings()` writes and `_persist_global_
        settings()` reads, and nothing in the app ever sets a bare
        `app_settings` on the window. The two `switch_behavior` call sites
        once spelled it without one and fell back to `settings["general"]`,
        the copy `_apply_global_settings()` put there at startup: the dialog
        showed that copy even after another account had changed the choice.
        Reading the shared file directly is what makes it show the current
        value; `_persist_global_settings()` no longer writes a stale copy
        back — it writes a global key only when this account changed it.
        The models folder is not in `_GENERAL_GLOBAL` and has no second route
        at all, so a wrong spelling there means the folder the user chose is
        silently never written and never read back.

        `getattr` is kept rather than a plain attribute read because
        `_apply_global_settings()` returns early when there is no `global_dir`
        (a legacy, account-less install), leaving the attribute unset.
        """
        return getattr(self.main_window, "_app_settings", None)

    def _close_action_value(self):
        """The "when I close the window" drop-down as a close_action value."""
        return CLOSE_ACTIONS[max(self._close_action_choice.GetSelection(), 0)]

    def _close_action_items(self):
        t = self.main_window.i18n.t
        return [t("close_action_background"), t("close_action_exit"), t("close_action_ask")]

    def _link_preview_style_items(self):
        """One entry per (position, verbosity), in core.link_preview_reading.STYLES order."""
        t = self.main_window.i18n.t
        return [t(key) for key in LINK_PREVIEW_STYLE_LABEL_KEYS]

    def _set_close_action_value(self, action):
        self._close_action_choice.SetSelection(
            CLOSE_ACTIONS.index(action) if action in CLOSE_ACTIONS else 0)

    def _load_switch_behavior(self):
        """Show the stored "when switching accounts" choice.

        Install-wide: read from the shared file, not from the copy
        `_apply_global_settings()` left in `settings["general"]` at startup,
        which another account may have changed since. That copy is seeded
        into the shared file on startup when the file lacks the key, so no
        value that only lived there is lost by reading the file instead.
        """
        switch_behavior = "single"
        app_settings = self._install_wide_settings()
        if app_settings is not None:
            # Checked on both sides of the read: a write can finish in between.
            pending = "switch_behavior" in getattr(self.main_window, "_pending_global", ())
            switch_behavior = app_settings.get("switch_behavior")
            if pending or "switch_behavior" in getattr(self.main_window, "_pending_global", ()):
                switch_behavior = self.main_window.settings["general"]["switch_behavior"]
        elif getattr(self.main_window, "settings", None):
            switch_behavior = self.main_window.settings.get("general", {}).get("switch_behavior", "single")

        if switch_behavior == "keep_open":
            self._switch_behavior_keep_open_rb.SetValue(True)
        else:
            self._switch_behavior_single_rb.SetValue(True)

    def _apply_switch_behavior(self, choices):
        """Add the "when switching accounts" choice to `choices` — only when
        the user changed it here (see _global_control_changed()).

        It used to go straight to the shared file with its own app.set(), a
        second write path beside _persist_global_settings(); it now goes with
        the rest through MainWindow.choose_global_settings(), which writes the
        shared file and the local copy (the only one a legacy install without
        a shared file has) together.
        """
        new_switch_behavior = (
            "keep_open" if self._switch_behavior_keep_open_rb.GetValue() else "single"
        )
        if self._global_control_changed("switch_behavior", new_switch_behavior):
            choices["switch_behavior"] = new_switch_behavior

    def _global_control_values(self):
        """{key: value its control shows now} for every install-wide key
        (app_settings._GENERAL_GLOBAL / _CONNECTION_GLOBAL) this dialog edits.

        Each value is read exactly as _apply_install_wide_values() reads it,
        so "differs from what was loaded" compares like with like. The other
        global keys are not controls here: the three first-run flags are set
        by the first-run questions, and autostart mirrors the Windows Run
        entry, applied through MainWindow._apply_autostart() only when the box
        differs from the registry.
        """
        values = {}
        if ready(self, "general"):
            sel = self._lang_combo.GetSelection()
            values.update({
                "language": self._lang_codes[sel] if sel != wx.NOT_FOUND else "pt-BR",
                "updates_enabled": self._updates_check.GetValue(),
                "alpha_updates_enabled": self._alpha_updates_check.GetValue(),
                "background_update_downloads": self._background_updates_check.GetValue(),
                "update_on_exit": self._update_on_exit_check.GetValue(),
                "close_action": self._close_action_value(),
                "update_ready_action": _UPDATE_READY_ACTIONS[
                    max(self._update_ready_choice.GetSelection(), 0)],
                "switch_behavior": (
                    "keep_open" if self._switch_behavior_keep_open_rb.GetValue() else "single"
                ),
            })
        if ready(self, "advanced"):
            values["wpp_all_updates"] = self._wpp_all_updates_check.GetValue()
            values["neonize_port"] = self._neonize_port_value()
        if ready(self, "notifications"):
            values["show_tray_icon"] = self._tray_icon_check.GetValue()
        if ready(self, "interface"):
            values["remove_button_shortcuts"] = self._remove_shortcuts_check.GetValue()
            values["start_hidden"] = self._start_hidden_check.GetValue()
        if ready(self, "connection"):
            values.update({
                "wpp_custom_api": self._custom_api_check.GetValue(),
                "wpp_engine": engines.engine_at(self._engine_choice.GetSelection()),
                "wpp_server": self._server_field.GetValue().strip(),
                "wpp_ws_server": self._ws_server_field.GetValue().strip(),
                "wpp_api_key": self._api_key_field.GetValue().strip(),
            })
        return values

    def _global_control_changed(self, key, value) -> bool:
        """Whether the user changed this install-wide control in this dialog.

        OK used to write every control back, touched or not, and these keys
        are shared by every account: a value this dialog merely showed went
        back over whatever another account chose while it was open — directly
        for switch_behavior, and through the next save for the rest, since a
        value differing from this account's snapshot is written by
        _persist_global_settings(). An untouched key is left alone instead,
        so it stays equal to the snapshot and the other account's value is
        pulled.

        No baseline (a caller that never ran _load_install_wide_values(),
        which the real dialog always runs from _load_values()) answers True:
        writing is what the dialog always did.
        """
        loaded = getattr(self, "_loaded_global_values", None) or {}
        return key not in loaded or value != loaded[key]

    def _load_install_wide_values(self, unit=None):
        """Show every install-wide setting this dialog edits, and remember
        what was shown — the baseline _global_control_changed() compares with.
        With `unit`, only the ones in it (settings_lazy.py).

        A half of _load_values() of its own so a stub can drive it with the
        apply half below (tests/test_global_settings_reconcile.py).

        Read from the shared file (MainWindow.install_wide_values()), not
        from this account's copy, which is only as fresh as its last save:
        the dialog showed a value another account had changed since. What is
        shown here is also the baseline OK compares with, so it has to be the
        value in effect for the install.
        """
        if unit not in (None, "general", "notifications", "advanced", "connection",
                        "interface"):
            return
        install_wide = self.main_window.install_wide_values()
        if wanted(unit, "interface"):
            self._remove_shortcuts_check.SetValue(
                install_wide.get("general", {}).get("remove_button_shortcuts", False))
            self._start_hidden_check.SetValue(
                install_wide.get("general", {}).get("start_hidden", False))
        if wanted(unit, "general"):
            lang_code = install_wide.get("general", {}).get("language", "pt-BR")
            if lang_code in self._lang_codes:
                self._lang_combo.SetSelection(self._lang_codes.index(lang_code))
            else:
                self._lang_combo.SetSelection(0)

        if wanted(unit, "notifications"):
            show_tray = install_wide.get("general", {}).get("show_tray_icon", True)
            self._tray_icon_check.SetValue(show_tray)

        if wanted(unit, "general"):
            updates = install_wide.get("general", {}).get("updates_enabled", True)
            self._updates_check.SetValue(updates)

            # Off unless explicitly enabled — including on installs whose
            # settings.json predates the option and has no key at all.
            alpha_updates = install_wide.get("general", {}).get(
                "alpha_updates_enabled", False
            )
            self._alpha_updates_check.SetValue(alpha_updates)

            background_updates = install_wide.get("general", {}).get(
                "background_update_downloads", False
            )
            self._background_updates_check.SetValue(background_updates)
            self._update_on_exit_check.SetValue(
                install_wide.get("general", {}).get("update_on_exit", False))
            self._set_close_action_value(
                resolve_close_action(install_wide.get("general", {})))
            update_ready = install_wide.get("general", {}).get("update_ready_action", ACTION_ASK)
            self._update_ready_choice.SetSelection(
                _UPDATE_READY_ACTIONS.index(update_ready)
                if update_ready in _UPDATE_READY_ACTIONS else 0)

        if wanted(unit, "advanced"):
            # Settings > Advanced (advanced_tab.py): off, the approved releases only.
            wpp_all_updates = install_wide.get("general", {}).get("wpp_all_updates", False)
            self._wpp_all_updates_check.SetValue(wpp_all_updates)
            # The Neonize bridge's port is the box's other value: install-wide,
            # kept aside while the engine shown is WPPConnect (advanced_tab.py).
            self._set_port_slot("neonize", local_api_port.parse_port(
                install_wide.get("connection", {}).get("neonize_port")))

        if wanted(unit, "general"):
            self._load_switch_behavior()

        if wanted(unit, "connection"):
            conn = install_wide.get("connection", {})
            custom_api = conn.get("wpp_custom_api", False)
            self._custom_api_check.SetValue(custom_api)

            # The stored engine, not one read off the address fields: the port
            # is this account's own and says nothing about the install's engine.
            engine = engines.engine_from_connection(
                {**conn, "wpp_engine": conn.get("wpp_engine", ""),
                 "wpp_port": getattr(self.main_window, "wpp_port", None)})
            self._engine_choice.SetSelection(engines.index_of(engine))
            self._loaded_engine = self._engine_shown = engine

            server = conn.get("wpp_server", "http://127.0.0.1")
            self._server_field.SetValue(server)

            ws_server = conn.get("wpp_ws_server", "ws://127.0.0.1")
            self._ws_server_field.SetValue(ws_server)

            # The shipped default rather than a placeholder. load_settings() and the
            # defaults backfill normally fill the key before this runs, so this is
            # consistency more than a live path — but a fallback that differs from
            # DEFAULT_SETTINGS would be written back on OK if it ever were reached.
            api_key = conn.get("wpp_api_key", DEFAULT_SETTINGS["connection"]["wpp_api_key"])
            self._api_key_field.SetValue(api_key)

        shown = self._global_control_values()
        if unit is None:
            self._loaded_global_values = shown
        else:
            # Only keys not seen yet: what the units opened earlier were showing
            # stays the baseline, or a change waiting for OK on one of them
            # would count as the value it started from and never be saved.
            self._loaded_global_values = {
                **shown, **(getattr(self, "_loaded_global_values", None) or {})}

    def _apply_install_wide_values(self) -> bool:
        """Write back the install-wide settings the user changed in this
        dialog, and apply them; returns whether the language changed.

        Each key only when its control differs from what was loaded — see
        _global_control_changed(). The language is reloaded only for a change
        made here: comparing the combo with the language on screen instead
        switched this window's language on an untouched OK whenever another
        account had changed it since this one started.

        What was applied becomes the new baseline, so OK after Apply does not
        write the same values again over a change another account made in
        between.
        """
        # Every install-wide key the user changed here, handed over at once to
        # MainWindow.choose_global_settings(): an explicit choice, written to
        # the shared file even when it equals what this account last pulled,
        # and under the save lock — see that method for the race each closes.
        choices = {}

        language_changed = False
        if ready(self, "general"):
            old_lang = self.main_window.i18n.language
            sel = self._lang_combo.GetSelection()
            new_lang = self._lang_codes[sel] if sel != wx.NOT_FOUND else "pt-BR"
            if self._global_control_changed("language", new_lang):
                choices["language"] = new_lang
                language_changed = new_lang != old_lang

            # Updates
            updates = self._updates_check.GetValue()
            if self._global_control_changed("updates_enabled", updates):
                choices["updates_enabled"] = updates
            alpha_updates = self._alpha_updates_check.GetValue()
            if self._global_control_changed("alpha_updates_enabled", alpha_updates):
                choices["alpha_updates_enabled"] = alpha_updates
            background_updates = self._background_updates_check.GetValue()
            if self._global_control_changed("background_update_downloads", background_updates):
                choices["background_update_downloads"] = background_updates
            update_on_exit = self._update_on_exit_check.GetValue()
            if self._global_control_changed("update_on_exit", update_on_exit):
                choices["update_on_exit"] = update_on_exit
            close_action = self._close_action_value()
            if self._global_control_changed("close_action", close_action):
                choices["close_action"] = close_action
            update_ready = _UPDATE_READY_ACTIONS[max(self._update_ready_choice.GetSelection(), 0)]
            if self._global_control_changed("update_ready_action", update_ready):
                choices["update_ready_action"] = update_ready

        if ready(self, "advanced"):
            wpp_all_updates = self._wpp_all_updates_check.GetValue()
            if self._global_control_changed("wpp_all_updates", wpp_all_updates):
                choices["wpp_all_updates"] = wpp_all_updates
            neonize_port = self._neonize_port_value()
            if self._global_control_changed("neonize_port", neonize_port):
                choices["neonize_port"] = neonize_port

        if ready(self, "general"):
            # Account switch behavior
            self._apply_switch_behavior(choices)

        # Tray icon: stored before the icon is created below, since
        # _init_tray() reads the setting it is about to follow.
        if ready(self, "notifications"):
            new_show_tray = self._tray_icon_check.GetValue()
            if self._global_control_changed("show_tray_icon", new_show_tray):
                choices["show_tray_icon"] = new_show_tray
        tray_changed = "show_tray_icon" in choices

        if ready(self, "interface"):
            remove_shortcuts = self._remove_shortcuts_check.GetValue()
            if self._global_control_changed("remove_button_shortcuts", remove_shortcuts):
                choices["remove_button_shortcuts"] = remove_shortcuts
                # Read once at startup (core/accessible_ab.py).
                self._restart_required = True
            start_hidden = self._start_hidden_check.GetValue()
            if self._global_control_changed("start_hidden", start_hidden):
                choices["start_hidden"] = start_hidden

        # Connection settings. The port is not here: it is this account's own
        # (the Node server it runs), written by _apply_values() every time.
        # Everything is stored now; with a new engine none of it reaches this
        # process, which keeps the API it started with until the restart.
        if ready(self, "connection"):
            live = self._engine_takes_effect_now()
            custom_api = self._custom_api_check.GetValue()
            if self._global_control_changed("wpp_custom_api", custom_api):
                choices["wpp_custom_api"] = custom_api
                if live:
                    self.main_window.wpp_custom_api = custom_api

            # The process keeps the engine it started with (main_window.wpp_engine)
            # until the restart _flag_restart_if_engine_changed() asks for.
            engine = engines.engine_at(self._engine_choice.GetSelection())
            if self._global_control_changed("wpp_engine", engine):
                choices["wpp_engine"] = engine

            server = self._server_field.GetValue().strip()
            if self._global_control_changed("wpp_server", server):
                choices["wpp_server"] = server
                if live:
                    self.main_window.wpp_server = server

            ws_server = self._ws_server_field.GetValue().strip()
            if self._global_control_changed("wpp_ws_server", ws_server):
                choices["wpp_ws_server"] = ws_server
                if live:
                    self.main_window.wpp_ws_server = ws_server

            api_key = self._api_key_field.GetValue().strip()
            if self._global_control_changed("wpp_api_key", api_key):
                choices["wpp_api_key"] = api_key
                if live:
                    self.main_window.wpp_api_key = api_key

        self.main_window.choose_global_settings(choices)

        if tray_changed:
            if choices["show_tray_icon"]:
                # Enable tray icon
                if self.main_window.tray_icon is None:
                    self.main_window._init_tray()
            elif self.main_window.tray_icon is not None:
                # Disable tray icon
                try:
                    self.main_window.tray_icon.RemoveIcon()
                    self.main_window.tray_icon.Destroy()
                except Exception:
                    pass
                self.main_window.tray_icon = None

        self._loaded_global_values = self._global_control_values()
        return language_changed

    def _on_settings_page_changed(self, event):
        """Notice when the transcription tab is the one now on screen."""
        event.Skip()
        index = event.GetSelection()
        if index == wx.NOT_FOUND or index >= self._notebook.GetPageCount():
            return
        if self._notebook.GetPage(index) is self._transcription_holder:
            self._enter_transcription_page()

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _apply_spell_check_mode(self):
        """Select the stored spell-check mode in the radio group.

        Shows the user's own choice, never Windows' current reading: the
        "follow Windows" option is what expresses the deference, so seeding
        the control from the registry instead would leave no way to tell the
        two apart — and no way to keep following Windows once it changed.
        spell_check_mode() (core/spell_checker.py) resolves the default and
        migrates the legacy `spell_check_enabled` bool.

        Its own method, rather than inline in _load_values(), so it can be
        exercised against a stub carrying just the radio — SettingsDialog is
        a wx.Dialog and cannot be built without a running wx.App.
        """
        mode = spell_check_mode(self.main_window.settings.get("general", {}))
        self._spell_check_radio.SetSelection(SPELL_CHECK_MODES.index(mode))

    def _on_virtual_buffer_toggle(self, event):
        if ready(self, "notifications"):
            self._sync_notification_content_enabled()
        self._sync_virtual_buffer_sound_labels()
        event.Skip()

    def _sync_virtual_buffer_sound_labels(self):
        """Update the Event sounds labels whose meaning changes while the
        virtual buffer is on."""
        if not ready(self, "sounds"):
            return
        vb_on = _virtual_buffer_selected(self)
        self._foreground_sound_choice.set_virtual_buffer(vb_on)
        if self._sound_events_list.GetCount() == len(SOUND_EVENTS):
            settings_for_pack = self._pack_event_settings.get(self._current_pack_id, {})
            self._sound_events_list.Freeze()
            try:
                for idx, (key, _default_filename) in enumerate(SOUND_EVENTS):
                    if sound_event_label_key(key, False) != sound_event_label_key(key, True):
                        enabled = sound_event_enabled(settings_for_pack.get(key), key)
                        self._sound_events_list.SetString(
                            idx, self._sound_event_label(key, enabled)
                        )
            finally:
                self._sound_events_list.Thaw()
        self._sound_events_page.Layout()

    def _sync_notification_content_enabled(self):
        """The notification-content choice only applies while background
        notifications are on; greyed out otherwise, but kept, so turning them
        back on restores the level the user had picked. The virtual buffer
        follows the content level too, so while it is on the choice stays
        open even with background notifications off."""
        # The box as it stands now, if its page is built: ticking it opens
        # the choice in the same Settings session.
        buffer_on = _virtual_buffer_selected(self)
        self._notification_content_radio.Enable(
            self._notifications_check.GetValue() or buffer_on)
        self._group_toast_order_radio.Enable(self._notifications_check.GetValue())

    def _load_values(self, unit=None):
        """Populate controls from current settings: those of `unit`, the one
        just built, or all of them (settings_lazy.py)."""
        # Language, updates, tray icon, account switch and the API connection:
        # install-wide, and loaded together because OK writes them back only
        # when changed here — see _global_control_changed().
        self._load_install_wide_values(unit)

        notifs = self.main_window.settings.get("general", {}).get("notifications_enabled", True)
        if wanted(unit, "notifications"):
            self._notifications_check.SetValue(notifs)
        content = self.main_window.settings.get("general", {}).get("notification_content", "full")
        if wanted(unit, "notifications"):
            # An unknown value opens on the default, as notification_content_level()
            # reads it everywhere else.
            self._notification_content_radio.SetSelection(
                NOTIFICATION_CONTENT_LEVELS.index(content)
                if content in NOTIFICATION_CONTENT_LEVELS else 0)
            order = self.main_window.settings.get("general", {}).get("group_toast_order", "participant")
            self._group_toast_order_radio.SetSelection(
                GROUP_TOAST_ORDERS.index(order)
                if order in GROUP_TOAST_ORDERS else 0)
            self._sync_notification_content_enabled()

        call_settings = self.main_window.settings.get("calls", {})
        if wanted(unit, "calls"):
            self._call_alerts_check.SetValue(call_settings.get("alerts_enabled", True))
            self._call_popup_check.SetValue(call_settings.get("popup_enabled", True))
            self._call_joined_check.SetValue(call_settings.get("announce_participant_joined", True))
            self._call_left_check.SetValue(call_settings.get("announce_participant_left", True))
            self._update_call_fields_state()

        profile_backup = self.main_window.settings.get("profile_backup", {})
        if wanted(unit, "backup"):
            # Shown as the value WinZapp actually applies (core/profile_backup.py):
            # a hand-edited 0, null or "abc" in settings.json would otherwise open
            # as a field the validation refuses, blocking OK for a user who only
            # came to change something else.
            self._close_snapshot_hours_field.SetValue(int(stored_hours(
                profile_backup.get("close_snapshot_min_hours", 24),
                DEFAULT_CLOSE_HOURS, CLOSE_HOURS_MINIMUM)))
            self._live_snapshot_check.SetValue(profile_backup.get("live_snapshot_enabled", False))
            self._live_snapshot_hours_field.SetValue(int(stored_hours(
                profile_backup.get("live_snapshot_interval_hours", 24),
                DEFAULT_LIVE_HOURS, LIVE_HOURS_MINIMUM)))
            self._live_snapshot_confirm_check.SetValue(profile_backup.get("live_snapshot_confirm", True))
            self._no_profile_snapshots_check.SetValue(profile_backup.get("snapshots_disabled", False))
            # What the box was when the dialog opened: turning it on here is what
            # offers to delete the copies already on disk (after OK/Apply).
            self._snapshots_disabled_loaded = self._no_profile_snapshots_check.GetValue()
            self._update_live_snapshot_fields()

        reactions = self.main_window.settings.get("reactions", {})
        if wanted(unit, "reactions"):
            self._fixed_quick_reactions_cb.SetValue(
                bool(reactions.get("fixed_quick_reactions", False))
            )
            self._set_quick_reaction_slots(reactions.get("quick_reaction_slots"))
            self._update_quick_reaction_fields()
            self._reaction_rows_cb.SetValue(bool(self.main_window.settings.get(
                "user_interface", {}).get("reaction_rows_enabled", False)))

        pasted_audio_as = self.main_window.settings.get("general", {}).get("pasted_audio_as", "audio")
        if wanted(unit, "audio"):
            self._pasted_audio_radio.SetSelection(
                PASTED_AUDIO_MODES.index(pasted_audio_as)
                if pasted_audio_as in PASTED_AUDIO_MODES else 0)

        files_settings = self.main_window.settings.get(save_location.SECTION, {})
        if wanted(unit, "storage"):
            self._save_folder_radio.SetSelection(
                save_location.mode_index(
                    files_settings.get(save_location.MODE_KEY, save_location.DEFAULT_MODE)
                )
            )
            self._save_folder_custom_field.SetValue(
                files_settings.get(save_location.CUSTOM_KEY, "") or ""
            )
            self._sync_save_folder_controls()

        keep_muted_silent = self.main_window.settings.get("general", {}).get(
            "keep_muted_chats_silent_when_open", True
        )
        discount_archived = self.main_window.settings.get("general", {}).get(
            "discount_archived_from_unread_badge", True
        )
        discount_muted = self.main_window.settings.get("general", {}).get(
            "discount_muted_from_unread_badge", True
        )
        # edit_alerts.GLOBAL_KEYS: the install-wide side of the edit alerts
        announce_edits = self.main_window.settings.get("general", {}).get(
            "announce_edited_messages", False
        )
        notify_edits = self.main_window.settings.get("general", {}).get(
            "notify_edited_messages", False
        )
        notify_reactions = self.main_window.settings.get("general", {}).get(
            "notify_reactions", True
        )
        if wanted(unit, "notifications"):
            self._keep_muted_silent_check.SetValue(keep_muted_silent)
            self._announce_edits_check.SetValue(announce_edits is True)
            self._notify_edits_check.SetValue(notify_edits is True)
            self._notify_reactions_check.SetValue(notify_reactions is not False)
            self._discount_archived_check.SetValue(discount_archived)
            self._discount_muted_check.SetValue(discount_muted)
            self._title_position_choice.SetSelection(
                1 if title_unread_first(self.main_window.settings) else 0)
            self._title_unit_choice.SetSelection(
                1 if title_counts_messages(self.main_window.settings) else 0)
            self._notification_burst_spin.SetValue(burst_limit(self.main_window.settings))

        announce_sync = self.main_window.settings.get("general", {}).get("announce_sync_events", True)
        if wanted(unit, "speech"):
            self._announce_sync_check.SetValue(announce_sync)

        if wanted(unit, "general"):
            self._apply_spell_check_mode()

        convert_emoticons = self.main_window.settings.get("general", {}).get("convert_emoticons", True)
        if wanted(unit, "general"):
            self._convert_emoticons_check.SetValue(emoticon_setting_enabled(convert_emoticons))

        if wanted(unit, "general"):
            ui_now = self.main_window.settings.get("user_interface", {})
            self._away_enabled_cb.SetValue(
                self.main_window.settings.get("user_interface", {}).get("away_enabled", True)
            )
            self._away_minutes_spin.SetValue(away_minutes(ui_now))
            self._away_minutes_spin.Enable(away_enabled(ui_now))
            self._stay_online_cb.SetValue(
                self.main_window.settings.get("user_interface", {}).get("stay_online_in_background", False)
            )

        # "off" unless the user chose otherwise — including for installs
        # whose settings.json predates the option and has no key at all.
        _mode = search_normalization_mode(
            self.main_window.settings.get("general", {}).get("search_normalization")
        )
        if wanted(unit, "general"):
            self._search_norm_radio.SetSelection(SEARCH_NORMALIZATION_MODES.index(_mode))

        from autostart import is_autostart_enabled
        if wanted(unit, "general"):
            self._autostart_check.SetValue(is_autostart_enabled())
            self._whatsapp_links_check.SetValue(self._whatsapp_links_registered())

        hk = self.main_window.settings.get("general", {}).get("global_hotkey")
        if wanted(unit, "general"):
            if hk and isinstance(hk, dict) and hk.get("vk"):
                from main_window.win32_helpers import _vk_mod_to_str
                self._hotkey_field.SetValue(_vk_mod_to_str(hk["vk"], hk.get("mod", 0)))
                self._hotkey_field._vk  = hk["vk"]
                self._hotkey_field._mod = hk.get("mod", 0)
            else:
                self._hotkey_field.SetValue("")
                self._hotkey_field._vk  = 0
                self._hotkey_field._mod = 0

        page_size = clamp_messages_page_size(
            self.main_window.settings.get("user_interface", {}).get("messages_page_size", 200))
        if wanted(unit, "messages"):
            self._messages_page_size_field.SetValue(page_size)

        ui_settings = self.main_window.settings.get("user_interface", {})
        page_jump_size = ui_settings.get("page_jump_size", ui_settings.get("page_up_down_step", 15))
        if wanted(unit, "messages"):
            self._page_jump_size_field.SetValue(
                settle_text(page_jump_size, 1, PAGE_JUMP_MAXIMUM, 15))

        focus_on_open = self.main_window.settings.get("user_interface", {}).get("focus_on_open", "message_field")
        if wanted(unit, "chats"):
            if focus_on_open == "unread_or_last":
                self._focus_unread_or_last_rb.SetValue(True)
            else:
                self._focus_message_field_rb.SetValue(True)
            self._load_open_position_options()
            self._load_bookmark_removal_options()

        if wanted(unit, "interface"):
            self._load_font_scale_options()
            self._load_appearance_options()
            self._load_status_bar_options()

        voice_record_focus = self.main_window.settings.get("user_interface", {}).get(
            "voice_record_focus", "send"
        )
        if wanted(unit, "audio"):
            if voice_record_focus == "discard":
                self._voice_focus_discard_rb.SetValue(True)
            else:
                self._voice_focus_send_rb.SetValue(True)

        message_list_mode = self.main_window.settings.get("user_interface", {}).get(
            "message_list_mode", "classic"
        )
        if wanted(unit, "messages"):
            # "dataview" was the old (now-removed) alternative mode name — treat
            # it as "listbox" so settings saved before the switch still resolve
            # to the equivalent current option.
            if message_list_mode in ("listbox", "dataview"):
                self._msg_list_mode_listbox_rb.SetValue(True)
            else:
                self._msg_list_mode_classic_rb.SetValue(True)

        show_listbox_count = self.main_window.settings.get("user_interface", {}).get(
            "show_listbox_item_count", False
        )
        if wanted(unit, "messages"):
            self._show_listbox_count_cb.SetValue(bool(show_listbox_count))
            self._sync_listbox_count_visibility()

        show_typing_row = self.main_window.settings.get("user_interface", {}).get(
            "show_typing_row", False
        )
        if wanted(unit, "messages"):
            self._show_typing_row_cb.SetValue(bool(show_typing_row))

        read_on_arrival = self.main_window.settings.get("user_interface", {}).get(
            "read_on_arrival_when_focused", False
        )
        if wanted(unit, "messages"):
            self._read_on_arrival_cb.SetValue(bool(read_on_arrival))
            self._message_field_wrap_cb.SetValue(bool(
                self.main_window.settings.get("user_interface", {}).get(
                    "message_field_wrap", False)))

        show_delivery_status = self.main_window.settings.get("user_interface", {}).get(
            "show_delivery_status_in_chat_list", True
        )
        if wanted(unit, "chats"):
            self._show_delivery_status_cb.SetValue(bool(show_delivery_status))

        open_communities_in_panel = self.main_window.settings.get("user_interface", {}).get(
            "open_communities_in_panel", True
        )
        if wanted(unit, "chats"):
            self._open_communities_in_panel_cb.SetValue(bool(open_communities_in_panel))

        keep_pinned_order = self.main_window.settings.get("user_interface", {}).get(
            "keep_pinned_chat_order", False
        )
        if wanted(unit, "chats"):
            self._keep_pinned_order_cb.SetValue(bool(keep_pinned_order))

            self._message_draft_radio.SetSelection(
                message_drafts.MODES.index(message_drafts.mode(self.main_window.settings)))
            self._persist_message_drafts_cb.SetValue(
                self.main_window.settings.get("user_interface", {}).get(
                    message_drafts.PERSIST_SETTING, True) is not False)

        preserve_typed_caption = self.main_window.settings.get("user_interface", {}).get(
            "preserve_typed_text_as_attachment_caption", True
        )
        if wanted(unit, "messages"):
            self._preserve_typed_caption_cb.SetValue(bool(preserve_typed_caption))

        bulk_action_shortcuts = self.main_window.settings.get("user_interface", {}).get(
            "bulk_action_shortcuts", True
        )
        if wanted(unit, "chats"):
            self._bulk_action_shortcuts_cb.SetValue(bool(bulk_action_shortcuts))

        confirm_mark_all_read = self.main_window.settings.get("user_interface", {}).get(
            "confirm_mark_all_read", True
        )
        if wanted(unit, "confirmations"):
            self._confirm_mark_all_read_cb.SetValue(bool(confirm_mark_all_read))

        confirm_clear_chat = self.main_window.settings.get("user_interface", {}).get(
            "confirm_clear_chat", True
        )
        if wanted(unit, "confirmations"):
            self._confirm_clear_chat_cb.SetValue(bool(confirm_clear_chat))

        confirm_delete_chat = self.main_window.settings.get("user_interface", {}).get(
            "confirm_delete_chat", True
        )
        if wanted(unit, "confirmations"):
            self._confirm_delete_chat_cb.SetValue(bool(confirm_delete_chat))

        confirm_archive_chat = self.main_window.settings.get("user_interface", {}).get(
            "confirm_archive_chat", True
        )
        if wanted(unit, "confirmations"):
            self._confirm_archive_chat_cb.SetValue(bool(confirm_archive_chat))

        confirm_delete_message = self.main_window.settings.get("user_interface", {}).get(
            "confirm_delete_message", True
        )
        if wanted(unit, "confirmations"):
            self._confirm_delete_message_cb.SetValue(bool(confirm_delete_message))

        confirm_resync_all = self.main_window.settings.get("user_interface", {}).get(
            "confirm_resync_all", True
        )
        if wanted(unit, "confirmations"):
            self._confirm_resync_all_cb.SetValue(bool(confirm_resync_all))

        confirm_resync_conversation = self.main_window.settings.get("user_interface", {}).get(
            "confirm_resync_conversation", True
        )
        if wanted(unit, "confirmations"):
            self._confirm_resync_conversation_cb.SetValue(bool(confirm_resync_conversation))

            self._warn_system_audio_cb.SetValue(bool(
                self.main_window.settings.get("user_interface", {}).get(
                    "warn_system_audio_recording", True)))

        space_selects = self.main_window.settings.get("user_interface", {}).get(
            "space_selects_in_selection_mode", True
        )
        if wanted(unit, "chats"):
            self._space_selects_cb.SetValue(bool(space_selects))

        escape_clears_selection = self.main_window.settings.get("user_interface", {}).get(
            "escape_clears_selection", True
        )
        if wanted(unit, "chats"):
            self._escape_clears_selection_cb.SetValue(bool(escape_clears_selection))

        escape_clears_filters = self.main_window.settings.get("user_interface", {}).get(
            "escape_clears_filters", True
        )
        if wanted(unit, "chats"):
            self._escape_clears_filters_cb.SetValue(bool(escape_clears_filters))

        escape_clears_message_search = self.main_window.settings.get(
            "user_interface", {}
        ).get("escape_clears_message_search", True)
        if wanted(unit, "chats"):
            self._escape_clears_message_search_cb.SetValue(
                bool(escape_clears_message_search)
            )

        keep_search_after_open = self.main_window.settings.get("user_interface", {}).get(
            "keep_search_after_open", False
        )
        if wanted(unit, "chats"):
            self._keep_search_after_open_cb.SetValue(bool(keep_search_after_open))

        auto_play_voice_in_sequence = self.main_window.settings.get("user_interface", {}).get(
            "auto_play_voice_in_sequence", True
        )
        if wanted(unit, "audio_playback"):
            self._auto_play_voice_in_sequence_cb.SetValue(bool(auto_play_voice_in_sequence))
            self._pause_voice_on_record_cb.SetValue(self.main_window.settings.get(
                "user_interface", {}).get("pause_voice_on_record", True))

        auto_focus_next_audio = self.main_window.settings.get("user_interface", {}).get(
            "auto_focus_next_audio", True
        )
        if wanted(unit, "audio_playback"):
            self._auto_focus_next_audio_cb.SetValue(bool(auto_focus_next_audio))

        selected_announce_position = self.main_window.settings.get("user_interface", {}).get(
            "selected_announcement_position", "end"
        )
        if wanted(unit, "chats"):
            if selected_announce_position == "start":
                self._selected_announce_start_rb.SetValue(True)
            else:
                self._selected_announce_end_rb.SetValue(True)
            if self.main_window.settings.get("user_interface", {}).get(
                    "unread_count_position", UNREAD_AFTER) == UNREAD_BEFORE:
                self._unread_position_before_rb.SetValue(True)
            else:
                self._unread_position_after_rb.SetValue(True)

        show_yesterday_label = self.main_window.settings.get("user_interface", {}).get(
            "show_yesterday_label", True
        )
        if wanted(unit, "messages"):
            self._show_yesterday_label_cb.SetValue(bool(show_yesterday_label))

        show_link_previews = self.main_window.settings.get("user_interface", {}).get(
            "show_link_previews", True
        )
        if wanted(unit, "messages"):
            self._show_link_previews_cb.SetValue(bool(show_link_previews))
            ui_settings = self.main_window.settings.get("user_interface", {})
            self._link_preview_style_choice.SetSelection(link_preview_style_index(
                ui_settings.get("link_preview_position"),
                ui_settings.get("link_preview_verbosity")))

        forwarded_prefix_enabled = self.main_window.settings.get("user_interface", {}).get(
            "forwarded_prefix_enabled", False
        )
        if wanted(unit, "messages"):
            self._forwarded_prefix_cb.SetValue(bool(forwarded_prefix_enabled))

        starred_prefix_enabled = self.main_window.settings.get("user_interface", {}).get(
            "starred_prefix_enabled", False
        )
        if wanted(unit, "messages"):
            self._starred_prefix_cb.SetValue(bool(starred_prefix_enabled))

        delete_media_from_phone = self.main_window.settings.get("user_interface", {}).get(
            "delete_media_from_phone", True
        )
        if wanted(unit, "messages"):
            self._delete_media_default_cb.SetValue(bool(delete_media_from_phone))

        forward_keep_link_preview = self.main_window.settings.get("user_interface", {}).get(
            "forward_keep_link_preview", True
        )
        if wanted(unit, "messages"):
            self._forward_keep_link_preview_cb.SetValue(bool(forward_keep_link_preview))

        forward_voice_as_voice = self.main_window.settings.get("user_interface", {}).get(
            "forward_voice_as_voice", False
        )
        if wanted(unit, "audio"):
            self._forward_voice_as_voice_cb.SetValue(bool(forward_voice_as_voice))

        conversation_video_media_viewer_dialog = self.main_window.settings.get(
            "user_interface", {}
        ).get("conversation_video_media_viewer_dialog", True)
        if wanted(unit, "messages"):
            self._conversation_video_media_viewer_dialog_cb.SetValue(
                bool(conversation_video_media_viewer_dialog)
            )

        status_media_viewer_dialog = self.main_window.settings.get("user_interface", {}).get(
            "status_media_viewer_dialog", True
        )
        if wanted(unit, "messages"):
            self._status_media_viewer_dialog_cb.SetValue(bool(status_media_viewer_dialog))

        voice_message_mode = self.main_window.settings.get("user_interface", {}).get(
            "voice_message_mode", "voice_message"
        )
        if wanted(unit, "audio"):
            if voice_message_mode == "voice_message":
                self._voice_msg_mode_voice_rb.SetValue(True)
            else:
                self._voice_msg_mode_audio_rb.SetValue(True)
            self._enter_transcribes_voice_cb.SetValue(bool(
                self.main_window.settings.get("user_interface", {}).get(
                    "enter_transcribes_voice_messages", False
                )
            ))

        if wanted(unit, "messages"):
            self._load_group_media_types(
                self.main_window.settings.get("user_interface", {}).get(
                    "group_media_default_types"
                )
            )

        self_reference_mode = self.main_window.settings.get("user_interface", {}).get(
            "self_reference_mode", "eu"
        )
        if wanted(unit, "messages"):
            if self_reference_mode == "voce":
                self._self_ref_voce_rb.SetValue(True)
            elif self_reference_mode == "custom":
                self._self_ref_other_rb.SetValue(True)
            else:
                self._self_ref_eu_rb.SetValue(True)
            self._self_ref_custom_field.SetValue(
                self.main_window.settings.get("user_interface", {}).get(
                    "self_reference_custom_word", ""
                )
            )
            self._update_self_reference_field_state()
        hide_own_sender = self.main_window.settings.get("user_interface", {}).get(
            "hide_own_sender_in_message_list", False
        )
        if wanted(unit, "messages"):
            self._hide_own_sender_cb.SetValue(bool(hide_own_sender))
            self._hide_unnamed_sender_numbers_cb.SetValue(
                self.main_window.settings.get("user_interface", {}).get(
                    "hide_unnamed_sender_numbers", False
                ) is True
            )

        if wanted(unit, "chats"):
            self._mark_unsaved_contacts_cb.SetValue(bool(
                self.main_window.settings.get("user_interface", {}).get(
                    "mark_unsaved_contacts", True
                )
            ))
            self._show_channels_cb.SetValue(
                self.main_window.settings.get("user_interface", {}).get(
                    "show_channels_in_chat_list", False
                ) is True
            )

        accessibility = self.main_window.settings.get("accessibility", {})
        if wanted(unit, "accessibility"):
            self._extended_sr_compat_check.SetValue(accessibility.get("extended_sr_compat_enabled", True))
            self._sapi_fallback_check.SetValue(accessibility.get("sapi_fallback_enabled", True))
            self._speak_in_background_check.SetValue(accessibility.get("speak_in_background", False))
            self._virtual_buffer_check.SetValue(accessibility.get("virtual_buffer_enabled", False))
            self._virtual_buffer_toasts_check.SetValue(
                accessibility.get("virtual_buffer_show_toasts", False))
            self._sync_spoken_content_button()

        speech = self.main_window.settings.get("speech_content", {})
        if wanted(unit, "speech"):
            self._announce_typing_check.SetValue(speech.get("announce_typing", True))
            self._announce_recording_check.SetValue(speech.get("announce_recording", True))
            self._announce_pinned_check.SetValue(speech.get("announce_pinned_messages", True))
            self._announce_group_multiple_check.SetValue(
                speech.get("announce_group_multiple_activity", True)
            )
            self._announce_conversations_update_start_check.SetValue(
                speech.get("announce_conversations_update_start", True)
            )
            self._announce_conversations_update_check.SetValue(
                speech.get("announce_conversations_update_complete", True)
            )
            self._announce_sync_progress_check.SetValue(speech.get("announce_sync_progress", True))
            self._announce_media_progress_check.SetValue(speech.get("announce_media_progress", True))
            self._announce_link_previews_check.SetValue(speech.get("announce_link_previews", True))
            self._speak_active_conv_check.SetValue(speech.get("speak_active_conv_messages", True))
            self._speak_other_conv_check.SetValue(speech.get("speak_other_conv_messages", True))
            self._load_message_reading_options()
        if wanted(unit, "audio"):
            self._silence_while_recording_check.SetValue(speech.get("silence_while_recording", False))
        if wanted(unit, "sounds"):
            self._typing_feedback.load(self.main_window.settings)

        if wanted(unit, "connection"):
            # The rest of the connection block is loaded by _load_install_wide_values().
            self._port_field.SetValue(self.main_window.wpp_port)

            self._update_fields_state()

        # Audio devices
        audio_devices_cfg = self.main_window.settings.get("audio_devices", {})
        if wanted(unit, "audio"):
            self._reload_audio_device_choices(
                prefer_output=audio_devices_cfg.get("output_device_name") or None,
                prefer_input=audio_devices_cfg.get("input_device_name") or None,
                prefer_effects=audio_devices_cfg.get("effects_output_device_name") or None,
            )
        noise_red = self.main_window.settings.get("general", {}).get("noise_reduction_enabled", False)
        if wanted(unit, "audio"):
            self._noise_reduction_check.SetValue(noise_red)
            self._load_noise_reducer_options()
            self._load_voice_recording_options()

        # Sound events / packs
        if wanted(unit, "sounds"):
            self.main_window.refresh_sound_packs()
            self._pack_event_settings = {}
            self._reload_sound_pack_choices()
            classic_sounds = self.main_window.settings.get("classic_sounds", {})
            self._classic_sounds_cb.SetValue(classic_sounds.get("whatsapp_2016", False))

        # Alert tones
        tones = self.main_window.settings.get("alert_tones", {})
        if wanted(unit, "sounds"):
            self._reload_alert_tone_choices()
            self._set_alert_combo(self._alert_private_combo, tones.get("private", "default"))
            self._alert_private_custom_field.SetValue(tones.get("private_custom_path", ""))
            self._set_alert_combo(self._alert_group_combo, tones.get("group", "default"))
            self._alert_group_custom_field.SetValue(tones.get("group_custom_path", ""))
            self._update_alert_custom_field_state()
            foreground = self.main_window.settings.get("foreground_sounds", {})
            self._foreground_sound_choice.select("active", foreground.get("active", "dedicated"))
            self._foreground_sound_choice.select("other", foreground.get("other", "dedicated"))
            self._foreground_sound_choice.set_virtual_buffer(_virtual_buffer_selected(self))

        # Storage
        storage = self.main_window.settings.get("storage", {})
        if wanted(unit, "storage"):
            self._auto_download_media_check.SetValue(storage.get("auto_download_media", True))
            self._media_max_days_field.SetValue(
                settle_text(storage.get("media_max_days", 30), *MEDIA_DAYS_RANGE, 30))
            self._media_max_mb_field.SetValue(
                settle_text(storage.get("media_max_mb", 100), *MEDIA_MB_RANGE, 100))
            self._probe_video_duration_check.SetValue(
                storage.get("probe_video_duration_on_download", False)
            )
            self._retain_group_temp_check.SetValue(
                storage.get("retain_group_temporary_messages", False)
            )
            self._load_auto_download_types(storage.get("auto_download_media_types"))
            self._update_auto_download_types_state()

        audio_playback = self.main_window.settings.get("audio_playback", {})
        if wanted(unit, "audio_playback"):
            self._mark_audio_played_check.SetValue(
                audio_playback.get("mark_audio_played_in_list", True)
            )
            self._hide_audio_speed_cb.SetValue(audio_playback.get("hide_speed_button", False))
            self._hide_audio_progress_cb.SetValue(audio_playback.get("hide_progress_bar", False))

        # This load used to sit inside _on_custom_api_toggle() instead of here,
        # so opening Settings showed the Audio playback speed with nothing
        # selected — whatever speed was saved — until the custom-API checkbox
        # happened to be toggled.
        saved_speed = audio_playback.get("audio_default_speed", 1.0)
        try:
            speed_idx = self._AUDIO_SPEED_STEPS.index(float(saved_speed))
        except (ValueError, TypeError):
            speed_idx = 0
        if wanted(unit, "audio_playback"):
            self._audio_speed_combo.SetSelection(speed_idx)
        if wanted(unit, "chat_lock"):
            self._load_chat_lock_values()
        if wanted(unit, "transcription"):
            self._load_transcription_values()
        if wanted(unit, "advanced"):
            self._load_advanced_values()

    def _chat_lock_timeout_labels(self):
        i18n = self.main_window.i18n
        return [
            i18n.t("chat_lock_timeout_never")
            if minutes == 0 else
            i18n.t("chat_lock_timeout_minutes").format(minutes=minutes)
            for minutes in AUTO_LOCK_MINUTE_OPTIONS
        ]

    def _selected_chat_lock_timeout_minutes(self) -> int:
        selection = self._chat_lock_timeout_choice.GetSelection()
        if 0 <= selection < len(AUTO_LOCK_MINUTE_OPTIONS):
            return AUTO_LOCK_MINUTE_OPTIONS[selection]
        return AUTO_LOCK_MINUTE_OPTIONS[0]

    def _set_chat_lock_timeout_minutes(self, minutes: int):
        try:
            selection = AUTO_LOCK_MINUTE_OPTIONS.index(int(minutes))
        except (TypeError, ValueError):
            selection = 0
        self._chat_lock_timeout_choice.SetSelection(selection)

    def _load_chat_lock_values(self):
        vault = getattr(self.main_window, "_chat_lock_vault", None)
        editable = bool(
            vault is not None
            and vault.configured
            and getattr(self.main_window, "_chat_lock_unlocked", False)
        )
        if editable:
            self._chat_lock_show_navigation_check.SetValue(
                not vault.hide_navigation
            )
            self._set_chat_lock_timeout_minutes(vault.auto_lock_minutes)
        else:
            # Do not display persisted privacy choices before authentication.
            self._chat_lock_show_navigation_check.SetValue(False)
            self._set_chat_lock_timeout_minutes(AUTO_LOCK_MINUTE_OPTIONS[0])
        for control in (
            self._chat_lock_show_navigation_check,
            self._chat_lock_timeout_choice,
            self._chat_lock_change_pin_btn,
            self._chat_lock_change_reveal_btn,
        ):
            control.Enable(editable)
        self._chat_lock_unlock_btn.SetLabel(self.main_window.i18n.t(
            "chat_lock_settings_ready"
            if editable else "chat_lock_settings_unlock"
        ))
        self._chat_lock_unlock_btn.Enable(not editable)

    def _apply_chat_lock_values(self):
        vault = getattr(self.main_window, "_chat_lock_vault", None)
        if not (
            vault is not None
            and vault.configured
            and getattr(self.main_window, "_chat_lock_unlocked", False)
        ):
            return
        show_navigation = self._chat_lock_show_navigation_check.GetValue()
        if show_navigation == vault.hide_navigation:
            self.main_window.set_chat_lock_navigation_hidden(
                not show_navigation
            )
        timeout = self._selected_chat_lock_timeout_minutes()
        if timeout != vault.auto_lock_minutes:
            self.main_window.set_chat_lock_timeout_minutes(timeout)

    def _set_alert_combo(self, combo, choice_key: str):
        try:
            idx = self._alert_choice_keys.index(choice_key)
        except ValueError:
            idx = 0
        combo.SetSelection(idx)

    def _reload_alert_tone_choices(self):
        """Populate both alert lists from the selected pack or its fallback."""
        i18n = self.main_window.i18n
        private_key = self._selected_alert_key(self._alert_private_combo)
        group_key = self._selected_alert_key(self._alert_group_combo)
        pack = self.main_window._sound_packs.get(getattr(self, "_current_pack_id", ""))
        discovered = discover_alert_tone_choices(pack, self.main_window._default_sound_pack)
        self._alert_choice_keys = ["default"] + [key for key, _label in discovered] + ["custom"]
        labels = [i18n.t("alert_tone_default")] + [label for _key, label in discovered] + [
            i18n.t("alert_tone_custom")
        ]
        self._alert_private_combo.Set(labels)
        self._alert_group_combo.Set(labels)
        self._set_alert_combo(self._alert_private_combo, private_key)
        self._set_alert_combo(self._alert_group_combo, group_key)

    def _selected_alert_key(self, combo) -> str:
        idx = combo.GetSelection()
        if idx != wx.NOT_FOUND and idx < len(self._alert_choice_keys):
            return self._alert_choice_keys[idx]
        return "default"

    # ── Audio Devices tab ────────────────────────────────────────────────────

    def _current_combo_device_name(self, combo, names):
        """Friendly name of whatever `combo` currently has selected (None for
        the "system default" first entry, or no selection at all)."""
        sel = combo.GetSelection()
        if sel > 0 and sel - 1 < len(names):
            return names[sel - 1]
        return None

    def _select_device_in_combo(self, combo, names, name):
        if name and name in names:
            combo.SetSelection(1 + names.index(name))
        else:
            combo.SetSelection(0)

    def _reload_audio_device_choices(self, prefer_output=None, prefer_input=None, prefer_effects=None):
        """(Re)populate the input/output/effects device combos.

        `prefer_output`/`prefer_input`/`prefer_effects` seed the initial
        selection from stored settings on first load; omit them on later calls
        (e.g. after a language change) so whatever's currently selected is
        preserved instead. A configured device that isn't currently enumerated
        (e.g. temporarily unplugged) is kept as an extra entry rather than
        silently dropped — reopening Settings while it's briefly unavailable
        must not wipe it from settings just because it's not in the combo's list.
        """
        i18n = self.main_window.i18n

        prev_output = prefer_output if prefer_output is not None else self._current_combo_device_name(
            self._audio_output_combo, getattr(self, "_audio_output_device_names", [])
        )
        self._audio_output_device_names = [name for _idx, name in enumerate_output_devices()]
        if prev_output and prev_output not in self._audio_output_device_names:
            self._audio_output_device_names.append(prev_output)
        self._audio_output_combo.Set(
            [i18n.t("audio_default_output_device")] + self._audio_output_device_names
        )
        self._select_device_in_combo(self._audio_output_combo, self._audio_output_device_names, prev_output)

        # Effects output shares the same output-device list; its own "default"
        # sentinel means "same device as the main output" (no separate routing).
        prev_effects = prefer_effects if prefer_effects is not None else self._current_combo_device_name(
            self._audio_effects_combo, getattr(self, "_audio_effects_device_names", [])
        )
        self._audio_effects_device_names = list(self._audio_output_device_names)
        if prev_effects and prev_effects not in self._audio_effects_device_names:
            self._audio_effects_device_names.append(prev_effects)
        self._audio_effects_combo.Set(
            [i18n.t("audio_default_output_device")] + self._audio_effects_device_names
        )
        self._select_device_in_combo(self._audio_effects_combo, self._audio_effects_device_names, prev_effects)

        prev_input = prefer_input if prefer_input is not None else self._current_combo_device_name(
            self._audio_input_combo, getattr(self, "_audio_input_device_names", [])
        )
        self._audio_input_device_names = [name for _idx, name in enumerate_input_devices()]
        if prev_input and prev_input not in self._audio_input_device_names:
            self._audio_input_device_names.append(prev_input)
        self._audio_input_combo.Set(
            [i18n.t("audio_default_input_device")] + self._audio_input_device_names
        )
        self._select_device_in_combo(self._audio_input_combo, self._audio_input_device_names, prev_input)

    # ── Soundpacks (Sound Events tab) ────────────────────────────────────────

    def _reload_sound_pack_choices(self, select_pack_id: "str | None" = None):
        """(Re)populate the pack combobox from main_window._sound_packs and
        show the given pack's (or the currently-active, or default) settings.
        Called on initial load and again after a successful pack import.
        """
        i18n = self.main_window.i18n
        packs = self.main_window._sound_packs
        self._sound_pack_ids = sorted(
            packs.keys(), key=lambda pid: (pid != DEFAULT_PACK_ID, packs[pid]["name"].lower())
        )
        pack_labels = [
            i18n.t("sound_pack_default_label") if pid == DEFAULT_PACK_ID else packs[pid]["name"]
            for pid in self._sound_pack_ids
        ]
        self._sound_pack_combo.Set(pack_labels)

        if select_pack_id and select_pack_id in self._sound_pack_ids:
            target = select_pack_id
        else:
            target = self.main_window.settings.get("active_sound_pack", DEFAULT_PACK_ID)
            if target not in self._sound_pack_ids:
                target = DEFAULT_PACK_ID if DEFAULT_PACK_ID in self._sound_pack_ids else (
                    self._sound_pack_ids[0] if self._sound_pack_ids else None
                )
        if not target:
            return

        # Seed working (in-memory, editable) settings for any pack not
        # already tracked this dialog session, from what's actually stored.
        stored = self.main_window.settings.get("sound_events", {})
        for pid in self._sound_pack_ids:
            if pid in self._pack_event_settings:
                continue
            pack_stored = stored.get(pid, {})
            self._pack_event_settings[pid] = {}
            for key, _default_filename in SOUND_EVENTS:
                cfg = pack_stored.get(key) or {}
                self._pack_event_settings[pid][key] = {
                    "enabled": sound_event_enabled(cfg, key),
                    "path": cfg.get("path", ""),
                }

        self._current_pack_id = target
        self._sound_pack_combo.SetSelection(self._sound_pack_ids.index(target))
        self._load_sound_events_display(target)
        self._reload_alert_tone_choices()

    def _sound_event_label(self, key: str, enabled: bool) -> str:
        """Item label spelling out the on/off state in text (', Ativado' /
        ', Desativado') since NVDA can't reliably read a CheckListBox item's
        checked state or checkbox role on Windows."""
        i18n = self.main_window.i18n
        state = i18n.t("sound_event_state_enabled") if enabled else i18n.t("sound_event_state_disabled")
        label_key = sound_event_label_key(key, _virtual_buffer_selected(self))
        return f"{i18n.t(label_key)}, {state}"

    def _load_sound_events_display(self, pack_id: str):
        """Populate the list's item labels (name + on/off state) from working
        settings for `pack_id`, and select/display the first event's path."""
        settings_for_pack = self._pack_event_settings.get(pack_id, {})
        labels = [
            self._sound_event_label(key, sound_event_enabled(settings_for_pack.get(key), key))
            for key, _default_filename in SOUND_EVENTS
        ]
        self._sound_events_list.Set(labels)
        if self._sound_events_list.GetCount() > 0:
            self._sound_events_list.SetSelection(0)
        self._update_sound_event_path_display()

    def _update_sound_event_path_display(self):
        """Show the resolved path for the currently-selected event: the
        user's own override for the current pack if they set one, else the
        path that would actually be used at runtime (current pack's file,
        falling back to the default pack's)."""
        idx = self._sound_events_list.GetSelection()
        if idx == wx.NOT_FOUND or idx >= len(SOUND_EVENTS):
            self._sound_event_path_field.ChangeValue("")
            return
        key = SOUND_EVENTS[idx][0]
        cfg = self._pack_event_settings.get(self._current_pack_id, {}).get(key) or {}
        override = cfg.get("path", "")
        if override:
            display_path = override
        else:
            from ui.dialogs.sound_event_files import displayed_path
            pack = self.main_window._sound_packs.get(self._current_pack_id)
            default_pack = self.main_window._default_sound_pack
            # The file Listen plays and the program uses, so the field and the
            # sound agree: the 2016 file when that option is on.
            display_path = displayed_path(pack, default_pack, key, "",
                                          self._classic_sounds_ticked()) or ""
        self._sound_event_path_field.ChangeValue(display_path)

    def _classic_sounds_ticked(self) -> bool:
        cb = getattr(self, "_classic_sounds_cb", None)
        return bool(cb is not None and cb.IsEnabled() and cb.GetValue())

    def _on_classic_sounds_toggle(self, event):
        """Ticking the old-sounds box without the files asks to download them;
        the box stays ticked only when they are there."""
        event.Skip()
        if not self._classic_sounds_cb.GetValue():
            self._update_sound_event_path_display()
            return
        i18n = self.main_window.i18n
        pack = self.main_window._default_sound_pack
        if classic_sounds_installed(pack):
            self._update_sound_event_path_display()
            return
        ask = wx.MessageDialog(
            self, i18n.t("sound_classic_2016_download_prompt"),
            i18n.t("sound_classic_2016_download_title"),
            wx.YES_NO | wx.YES_DEFAULT | wx.ICON_QUESTION)
        answer = ask.ShowModal()
        ask.Destroy()
        if answer != wx.ID_YES:
            self._classic_sounds_cb.SetValue(False)
            self._update_sound_event_path_display()
            return
        import threading
        from core import classic_sounds_download as dl
        outcome = {}

        def work():
            try:
                dl.download_classic_sounds(pack["dir"])
            except dl.DownloadError as exc:
                outcome["error"] = exc
            except Exception as exc:  # never leave the dialog waiting
                outcome["error"] = dl.DownloadError(dl.NETWORK, str(exc))

        worker = threading.Thread(target=work, daemon=True)
        progress = wx.ProgressDialog(
            i18n.t("sound_classic_2016_download_title"),
            i18n.t("sound_classic_2016_downloading"), parent=self,
            style=wx.PD_APP_MODAL)
        worker.start()
        while worker.is_alive():
            progress.Pulse()
            wx.MilliSleep(100)
        progress.Destroy()
        error = outcome.get("error")
        if error is None and classic_sounds_installed(pack):
            self._update_sound_event_path_display()
            return
        self._classic_sounds_cb.SetValue(False)
        self._update_sound_event_path_display()
        key = ("sound_classic_2016_download_not_writable"
               if error is not None and error.kind == "write"
               else "sound_classic_2016_download_failed")
        wx.MessageBox(i18n.t(key), i18n.t("sound_classic_2016_label").replace("&", ""),
                      wx.OK | wx.ICON_WARNING, self)

    def _on_sound_pack_selected(self, event):
        idx = self._sound_pack_combo.GetSelection()
        if idx == wx.NOT_FOUND or idx >= len(self._sound_pack_ids):
            return
        self._current_pack_id = self._sound_pack_ids[idx]
        self._load_sound_events_display(self._current_pack_id)
        self._reload_alert_tone_choices()
        event.Skip()

    # ── Files and saving tab ────────────────────────────────────────────────

    def _sync_save_folder_controls(self):
        """Enable the custom-folder controls only for the mode that uses them.

        Disabled rather than hidden: hiding reflows the tab every time the
        radio moves, and a control that appears and disappears under a screen
        reader is harder to follow than one that is consistently there and
        consistently unavailable. Disabling also takes them out of the tab
        order, so they are not dead stops for someone arrowing through.
        """
        is_custom = (
            save_location.mode_from_index(self._save_folder_radio.GetSelection())
            == save_location.MODE_CUSTOM
        )
        for control in (self._save_folder_custom_label,
                        self._save_folder_custom_field,
                        self._save_folder_browse_btn):
            control.Enable(is_custom)

    @staticmethod
    def _whatsapp_links_registered() -> bool:
        """Whether Windows currently has WinZapp registered for whatsapp:
        links. Read from the registry itself, so the box never claims an
        association a reinstall or a moved folder has broken."""
        if sys.platform != "win32":
            return False
        try:
            from core import whatsapp_link_association
            return whatsapp_link_association.is_registered()
        except Exception:
            return False

    def _on_save_folder_mode_changed(self, event):
        self._sync_save_folder_controls()
        event.Skip()

    def _on_browse_save_folder(self, event):
        """Pick the custom folder through Explorer's own folder picker.

        defaultPath is whatever the field currently holds, when that is still a
        real directory — reopening the picker on the folder the user already
        chose is the difference between adjusting a choice and making it again
        from the drive root.
        """
        i18n = self.main_window.i18n
        current = (self._save_folder_custom_field.GetValue() or "").strip()
        try:
            default_path = current if current and os.path.isdir(current) else ""
        except (OSError, ValueError):
            default_path = ""
        with wx.DirDialog(
            self,
            message=i18n.t("save_folder_browse_dialog_title"),
            defaultPath=default_path,
            style=wx.DD_DEFAULT_STYLE,
        ) as dlg:
            if dlg.ShowModal() != wx.ID_OK:
                return
            chosen = dlg.GetPath()
        self._save_folder_custom_field.SetValue(chosen)
        self._save_folder_custom_field.SetFocus()

    def _on_import_sound_pack_folder(self, event):
        i18n = self.main_window.i18n
        with wx.DirDialog(
            self, message=i18n.t("select_folder_dialog_title"),
            style=wx.DD_DEFAULT_STYLE,
        ) as dir_dlg:
            if dir_dlg.ShowModal() != wx.ID_OK:
                return
            source_path = dir_dlg.GetPath()

        self._process_imported_soundpack(source_path)

    def _on_import_sound_pack_zip(self, event):
        i18n = self.main_window.i18n
        dlg = wx.FileDialog(
            self,
            message=i18n.t("select_soundpack_zip_dialog_title"),
            wildcard="Sound Packs (*.zip)|*.zip",
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        )
        if dlg.ShowModal() != wx.ID_OK:
            dlg.Destroy()
            return
        source_path = dlg.GetPath()
        dlg.Destroy()

        self._process_imported_soundpack(source_path)

    def _process_imported_soundpack(self, source_path: str):
        i18n = self.main_window.i18n
        ok, err_key, new_pack_id = import_soundpack(
            source_path, self.main_window.sound_system.sound_dir
        )
        if not ok:
            wx.MessageBox(
                i18n.t(err_key),
                i18n.t("error").format(app_name=self.main_window.app_name),
                wx.OK | wx.ICON_ERROR, self,
            )
            return

        self.main_window.refresh_sound_packs()
        self._reload_sound_pack_choices(select_pack_id=new_pack_id)
        # Selects the new pack programmatically (SetSelection(), which fires
        # no event) — mark dirty directly, same reason _toggle_current_sound_
        # event()/_set_all_sound_events() below do.
        self._mark_dirty()
        wx.MessageBox(
            i18n.t("soundpack_import_success"),
            i18n.t("settings_title"),
            wx.OK | wx.ICON_INFORMATION, self,
        )

    def _on_engine_choice(self, event):
        """Pick an engine: the switch and the addresses follow it. Neonize has
        a fixed local address; only the custom engine lets the user type one."""
        engine = engines.engine_at(self._engine_choice.GetSelection())
        if not self._bridge_allows(engine):
            # Same rule as the first-run question: not offered an engine that
            # could only end in an error (no bridge installed next to WinZapp).
            i18n = self.main_window.i18n
            wx.MessageBox(i18n.t("neonize_bridge_unavailable_message"),
                          i18n.t("neonize_bridge_unavailable_title"),
                          wx.OK | wx.ICON_ERROR, self)
            self._engine_choice.SetSelection(engines.index_of(self._engine_shown))
            event.Skip()
            return
        self._engine_shown = engine
        self._custom_api_check.SetValue(engines.uses_custom_api(engine))
        fixed = engines.fixed_address(engine, engines.neonize_port(self.main_window.settings))
        if fixed is not None:
            server, ws_server, port = fixed
            self._server_field.SetValue(server)
            self._ws_server_field.SetValue(ws_server)
            self._port_field.SetValue(port)
        self._update_fields_state()
        self._sync_fixed_port_field()
        event.Skip()

    def _bridge_allows(self, engine) -> bool:
        from core import neonize_bridge_process as bridge
        return engines.can_choose(
            engine, bridge.command(bridge.bridge_dir()) is not None, self._loaded_engine)

    def _update_fields_state(self):
        is_custom = engines.addresses_editable(
            engines.engine_at(self._engine_choice.GetSelection()))
        self._server_field.Enable(is_custom)
        self._ws_server_field.Enable(is_custom)
        self._api_key_field.Enable(is_custom)
        # The bundled API's port is chosen per account at start, or fixed in
        # Advanced (core/local_api_port.py); this one is the custom server's.
        self._port_field.Enable(is_custom)

    def _update_self_reference_field_state(self):
        is_other = self._self_ref_other_rb.GetValue()
        self._self_ref_custom_field.Enable(is_other)

    def _on_self_reference_toggle(self, event):
        self._update_self_reference_field_state()
        event.Skip()

    # ── Sound events tab ─────────────────────────────────────────────────────

    def _on_dialog_char_hook(self, event):
        touch_timeout = getattr(
            self.main_window, "touch_chat_lock_timeout", None
        )
        if callable(touch_timeout):
            touch_timeout()
        if (event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
                and ready(self, "sounds")
                and wx.Window.FindFocus() is getattr(self, "_sound_events_list", None)):
            self._toggle_current_sound_event()
            return  # swallow — do NOT Skip, so it doesn't also fire the OK button
        if is_search_shortcut(event.GetKeyCode(), event.ControlDown(),
                              event.AltDown(), event.ShiftDown()):
            self._notebook.search_field.SetFocus()
            return
        event.Skip()

    def _on_chat_lock_settings_unlock(self, event):
        unlock = getattr(self.main_window, "unlock_chat_lock_settings", None)
        if callable(unlock) and unlock():
            self._load_chat_lock_values()
            self._chat_lock_page.Layout()
            self.Layout()

    def _on_chat_lock_policy_changed(self, event):
        touch_timeout = getattr(
            self.main_window, "touch_chat_lock_timeout", None
        )
        if callable(touch_timeout):
            touch_timeout()
        # Let the dialog-level dirty tracker see the command event too.
        event.Skip()

    def _on_chat_lock_change_pin(self, event):
        change = getattr(self.main_window, "change_chat_lock_pin", None)
        if callable(change):
            change()
            self._load_chat_lock_values()

    def _on_chat_lock_change_reveal(self, event):
        change = getattr(
            self.main_window, "change_chat_lock_reveal_code", None
        )
        if callable(change):
            change()
            self._load_chat_lock_values()

    def _on_sound_event_selected(self, event):
        self._sound_event_files.preview.stop()
        self._update_sound_event_path_display()

    def _on_sound_event_list_key_down(self, event):
        if event.GetKeyCode() in (wx.WXK_SPACE, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._toggle_current_sound_event()
        else:
            event.Skip()

    def _toggle_current_sound_event(self):
        idx = self._sound_events_list.GetSelection()
        if idx == wx.NOT_FOUND or idx >= len(SOUND_EVENTS):
            return
        key = SOUND_EVENTS[idx][0]
        settings_for_pack = self._pack_event_settings.setdefault(self._current_pack_id, {})
        entry = settings_for_pack.setdefault(
            key, {"enabled": sound_event_enabled(None, key), "path": ""})
        entry["enabled"] = not sound_event_enabled(entry, key)
        self._sound_events_list.SetString(idx, self._sound_event_label(key, entry["enabled"]))
        self._sound_events_list.SetSelection(idx)
        # SetString()/SetSelection() on a ListBox fire no change event of
        # their own to bubble up to _mark_dirty() — mark directly.
        self._mark_dirty()

    def _on_sound_event_path_changed(self, event):
        idx = self._sound_events_list.GetSelection()
        if idx == wx.NOT_FOUND or idx >= len(SOUND_EVENTS):
            return
        key = SOUND_EVENTS[idx][0]
        settings_for_pack = self._pack_event_settings.setdefault(self._current_pack_id, {})
        entry = settings_for_pack.setdefault(key, {"enabled": True, "path": ""})
        entry["path"] = self._sound_event_path_field.GetValue()
        event.Skip()

    def _set_all_sound_events(self, value: bool):
        settings_for_pack = self._pack_event_settings.setdefault(self._current_pack_id, {})
        for idx, (key, _default_filename) in enumerate(SOUND_EVENTS):
            entry = settings_for_pack.setdefault(key, {"enabled": True, "path": ""})
            entry["enabled"] = value
            self._sound_events_list.SetString(idx, self._sound_event_label(key, value))
        self._mark_dirty()

    # ── Alert tones tab ──────────────────────────────────────────────────────

    def _update_alert_custom_field_state(self):
        is_custom_private = self._alert_private_combo.GetSelection() == len(self._alert_choice_keys) - 1
        self._alert_private_custom_label.Show(is_custom_private)
        self._alert_private_custom_field.Show(is_custom_private)
        self._alert_private_browse_btn.Show(is_custom_private)

        is_custom_group = self._alert_group_combo.GetSelection() == len(self._alert_choice_keys) - 1
        self._alert_group_custom_label.Show(is_custom_group)
        self._alert_group_custom_field.Show(is_custom_group)
        self._alert_group_browse_btn.Show(is_custom_group)

        self._update_alert_preview_visibility()
        self._alert_page.Layout()

    def _browse_alert_tone(self, field):
        """Fill a custom alert-tone path field from a file chooser."""
        path = pick_sound_file(self, self.main_window.i18n, field.GetValue())
        if path:
            field.SetValue(path)  # EVT_TEXT marks the settings dirty
            field.SetFocus()

    def _update_alert_preview_visibility(self):
        """Show each preview button only when there is a sound to play.

        With "Personalizado" and no existing file in its path field, the
        button used to stay and answer a press with an error box.
        """
        if not self._alert_private_preview_btn:
            return  # the dialog closed while a delayed check was pending
        changed = False
        for combo, field, button, preview in (
            (self._alert_private_combo, self._alert_private_custom_field,
             self._alert_private_preview_btn, self._alert_private_preview),
            (self._alert_group_combo, self._alert_group_custom_field,
             self._alert_group_preview_btn, self._alert_group_preview),
        ):
            show = alert_tone_previewable(self._selected_alert_key(combo), field.GetValue())
            if show == button.IsShown():
                continue
            if not show:
                preview.stop()
            button.Show(show)
            changed = True
        if changed:
            self._alert_page.Layout()

    def _on_alert_custom_path_changed(self, event):
        # Skip first: the dialog-level EVT_TEXT binding is what marks the
        # settings dirty, and it only runs if this handler lets it through.
        event.Skip()
        # Re-armed on each keystroke, so the check runs once typing pauses.
        pending = getattr(self, "_alert_path_check", None)
        if pending is not None and pending.IsRunning():
            pending.Restart(CUSTOM_PATH_CHECK_DELAY_MS)
        else:
            self._alert_path_check = wx.CallLater(
                CUSTOM_PATH_CHECK_DELAY_MS, self._update_alert_preview_visibility)

    def _on_alert_choice_changed(self, event):
        self._update_alert_custom_field_state()
        # Changing the selection invalidates whatever was previewing —
        # stop it and reset that button back to "play" immediately.
        if event.GetEventObject() is self._alert_private_combo:
            self._alert_private_preview.stop()
        else:
            self._alert_group_preview.stop()
        event.Skip()

    def _resolve_alert_preview_path(self, kind: str) -> str:
        """Resolve whatever the private/group Alert Tones combo currently
        has selected to an absolute path, for the preview buttons."""
        if kind == "private":
            combo, custom_field = self._alert_private_combo, self._alert_private_custom_field
        else:
            combo, custom_field = self._alert_group_combo, self._alert_group_custom_field
        idx = combo.GetSelection()
        if idx == wx.NOT_FOUND or idx >= len(self._alert_choice_keys):
            return ""
        choice = self._alert_choice_keys[idx]
        active_pack = self.main_window.get_active_sound_pack()
        default_pack = self.main_window._default_sound_pack
        return resolve_alert_tone_path(active_pack, default_pack, choice, custom_field.GetValue().strip())

    def _on_custom_api_toggle(self, event):
        self._update_fields_state()
        self._sync_fixed_port_field()
        event.Skip()

    def _on_storage_manager(self, event):
        from main_window.storage_management import open_manager
        requested = open_manager(self, self.main_window)
        if requested == "backups":
            self._backup_dialog.open()
        elif requested == "models":
            self._notebook.SetSelection(self._notebook.FindPage(self._transcription_holder))

    def _on_media_cleanup(self, event):
        """Open the media cleanup window over Settings."""
        from ui.dialogs.media_cleanup_dialog import MediaCleanupDialog

        dialog = MediaCleanupDialog(self, self.main_window)
        try:
            dialog.ShowModal()
        finally:
            dialog.Destroy()

    def _on_call_audio_settings(self, event):
        """Open the call microphone/speaker chooser, if the app can.

        Looked up when the button is pressed rather than when it is built, for
        the reason given where it is bound.
        """
        opener = getattr(self.main_window, "open_call_audio_settings", None)
        if opener is None:
            return
        # Parented to this dialog, so the chooser cannot end up underneath it.
        opener(event, parent=self)

    def _on_call_video_settings(self, event):
        """Open the call camera chooser, if the app can.

        Same lookup-at-press-time reasoning as _on_call_audio_settings above.
        """
        opener = getattr(self.main_window, "open_call_audio_settings", None)
        if opener is None:
            return
        opener(event, parent=self, include_audio=False, include_camera=True)

    def _on_call_translation_settings(self, event):
        opener = getattr(self.main_window, "open_live_translation_settings", None)
        if opener is not None:
            opener(parent=self)

    def _on_call_alerts_toggle(self, event):
        self._update_call_fields_state()
        event.Skip()

    def _update_call_fields_state(self):
        """A popup is meaningful only while incoming-call alerts are enabled."""
        self._call_popup_check.Enable(self._call_alerts_check.GetValue())

    def _on_live_snapshot_toggle(self, event):
        self._update_live_snapshot_fields()
        event.Skip()

    def _quick_reaction_slot_text(self, position: int, emoji: str) -> str:
        return self.main_window.i18n.t("reactions_slot_row").format(
            position=position + 1, emoji=emoji
        )

    def _fill_quick_reaction_slots(self):
        """Write the twelve rows in place (SetItem, not a rebuild), so the
        focused row keeps its position after a choice or a language change."""
        slots_list = self._quick_reaction_slots_list
        slots_list.Freeze()
        try:
            for position, emoji in enumerate(self._quick_reaction_slots):
                text = self._quick_reaction_slot_text(position, emoji)
                if position < slots_list.GetItemCount():
                    slots_list.SetItem(position, 0, text)
                else:
                    slots_list.Append((text,))
        finally:
            slots_list.Thaw()

    def _set_quick_reaction_slots(self, slots):
        self._quick_reaction_slots = fixed_quick_reactions(slots)
        self._fill_quick_reaction_slots()

    def _on_fixed_quick_reactions_toggle(self, event):
        self._update_quick_reaction_fields()
        event.Skip()

    def _update_quick_reaction_fields(self):
        """The rows only mean something while fixed quick reactions are on.
        Hidden rather than disabled, like the live backup options, so Tab and
        the screen reader do not walk through options that do nothing."""
        show = self._fixed_quick_reactions_cb.GetValue()
        for control in (self._quick_reaction_slots_label,
                        self._quick_reaction_slots_list,
                        self._reset_quick_reactions_btn):
            control.Show(show)
        self._reactions_page.Layout()

    def _on_quick_reaction_slot_activated(self, event):
        """Enter on a row opens the full emoji picker for that row."""
        position = event.GetIndex()
        if not 0 <= position < len(self._quick_reaction_slots):
            return
        i18n = self.main_window.i18n
        emoji = choose_reaction_emoji(
            self._reactions_dialog, i18n,
            title=i18n.t("reactions_pick_title").format(position=position + 1),
            hint_text=i18n.t("reactions_pick_hint"),
            ok_label=i18n.t("reactions_pick_ok"),
        )
        if emoji:
            self._set_quick_reaction_slots(
                assign_quick_reaction(self._quick_reaction_slots, position, emoji)
            )
            self._mark_dirty()
        self._quick_reaction_slots_list.Focus(position)
        self._quick_reaction_slots_list.Select(position)

    def _on_reset_quick_reactions(self, event):
        self._set_quick_reaction_slots(list(DEFAULT_QUICK_REACTIONS))
        self._mark_dirty()
        # Focus stays on the button, so nothing else would tell the user the
        # twelve rows just changed.
        self.main_window.output(
            self.main_window.i18n.t("reactions_reset_done"), interrupt=True
        )

    def _update_live_snapshot_fields(self):
        """The interval and the confirmation only mean something while the
        backup with WinZapp open is on, and nothing on the tab but the "keep
        no copies" box means anything while that one is ticked. Hidden rather
        than disabled, so Tab and the screen reader do not walk through
        options that do nothing."""
        copies_on = not self._no_profile_snapshots_check.GetValue()
        for control in (self._close_snapshot_hours_label,
                        self._close_snapshot_hours_field,
                        self._live_snapshot_check):
            control.Show(copies_on)
        show = copies_on and self._live_snapshot_check.GetValue()
        for control in (self._live_snapshot_hours_label,
                        self._live_snapshot_hours_field,
                        self._live_snapshot_confirm_check):
            control.Show(show)
        self._profile_backup_page.Layout()

    def _offer_to_delete_profile_snapshots(self):
        """After OK/Apply: if "keep no copies" was just turned on and copies
        exist, ask whether to delete them — the space is the whole point.

        Asked, with No as the default, because it cannot be undone: the copy
        is what spares a re-pairing when the profile breaks. Nothing is asked
        when there is nothing on disk, and Apply followed by OK asks once.
        """
        turned_on = (self._no_profile_snapshots_check.GetValue()
                     and not getattr(self, "_snapshots_disabled_loaded", False))
        self._snapshots_disabled_loaded = self._no_profile_snapshots_check.GetValue()
        if not turned_on:
            return
        size_of = getattr(self.main_window, "profile_snapshots_size", None)
        size = size_of() if callable(size_of) else 0
        if not size:
            return
        i18n = self.main_window.i18n
        answer = wx.MessageBox(
            i18n.t("profile_backup_delete_question").format(
                size=snapshot_size_text(size, i18n.t("decimal_separator"))),
            i18n.t("tab_profile_backup").replace("&", ""),
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
            self,
        )
        if answer == wx.YES:
            self.main_window.delete_profile_snapshots()

    def _validate(self) -> bool:
        """Return True if all values are valid; show an error and return False otherwise."""
        if ready(self, "storage"):
            # Custom save folder: only meaningful when that mode is the one
            # selected, and only worth refusing when the folder does not exist.
            # Saying so here beats accepting it silently — resolve_save_dialog_folder()
            # would fall back to Downloads and the user would be left thinking the
            # setting does not work.
            if (save_location.mode_from_index(self._save_folder_radio.GetSelection())
                    == save_location.MODE_CUSTOM):
                custom = (self._save_folder_custom_field.GetValue() or "").strip()
                try:
                    custom_ok = bool(custom) and os.path.isdir(custom)
                except (OSError, ValueError):
                    custom_ok = False
                if not custom_ok:
                    wx.MessageBox(
                        self.main_window.i18n.t("save_folder_custom_missing"),
                        self.main_window.i18n.t("error").format(
                            app_name=self.main_window.app_name),
                        wx.OK | wx.ICON_ERROR,
                        self,
                    )
                    self._notebook.SetSelection(
                        self._notebook.FindPage(self._files_page))
                    self._save_folder_custom_field.SetFocus()
                    return False

        if ready(self, "messages"):
            page_size_str = str(read_number(self._messages_page_size_field, 1, MAX_MESSAGES_PAGE_SIZE))
            try:
                page_size = int(page_size_str)
                if not 1 <= page_size <= MAX_MESSAGES_PAGE_SIZE:
                    raise ValueError
            except ValueError:
                wx.MessageBox(
                    self.main_window.i18n.t("invalid_messages_page_size").format(
                        max=MAX_MESSAGES_PAGE_SIZE),
                    self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                self._messages_page_size_field.SetFocus()
                return False

            page_jump_size_str = str(read_number(self._page_jump_size_field, 1, PAGE_JUMP_MAXIMUM))
            try:
                page_jump_size = int(page_jump_size_str)
                if page_jump_size < 1:
                    raise ValueError
            except ValueError:
                wx.MessageBox(
                    self.main_window.i18n.t("invalid_page_jump_size"),
                    self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                self._page_jump_size_field.SetFocus()
                return False

        if ready(self, "connection"):
            port_str = str(read_number(self._port_field, *PORT_RANGE))
            try:
                port = int(port_str)
                if not (1024 <= port <= 65535):
                    raise ValueError
            except ValueError:
                wx.MessageBox(
                    self.main_window.i18n.t("invalid_port"),
                    self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                self._port_field.SetFocus()
                return False

            if self._custom_api_check.GetValue():
                server_str = self._server_field.GetValue().strip()
                ws_server_str = self._ws_server_field.GetValue().strip()
                if not server_str:
                    wx.MessageBox(
                        self.main_window.i18n.t("invalid_server_url"),
                        self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                        wx.OK | wx.ICON_ERROR,
                        self,
                    )
                    self._server_field.SetFocus()
                    return False
                if not ws_server_str:
                    wx.MessageBox(
                        self.main_window.i18n.t("invalid_ws_server_url"),
                        self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                        wx.OK | wx.ICON_ERROR,
                        self,
                    )
                    self._ws_server_field.SetFocus()
                    return False

        if ready(self, "storage"):
            # Storage: media download day/size limits — 0 is the documented
            # "unlimited" sentinel, so only negative or non-integer values are
            # rejected.
            max_days_str = str(read_number(self._media_max_days_field, *MEDIA_DAYS_RANGE))
            try:
                max_days = int(max_days_str)
                if max_days < 0:
                    raise ValueError
            except ValueError:
                self._notebook.SetSelection(self._notebook.FindPage(self._storage_page))
                wx.MessageBox(
                    self.main_window.i18n.t("invalid_media_max_days"),
                    self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                self._media_max_days_field.SetFocus()
                return False

            max_mb_str = str(read_number(self._media_max_mb_field, *MEDIA_MB_RANGE))
            try:
                max_mb = int(max_mb_str)
                if max_mb < 0:
                    raise ValueError
            except ValueError:
                self._notebook.SetSelection(self._notebook.FindPage(self._storage_page))
                wx.MessageBox(
                    self.main_window.i18n.t("invalid_media_max_mb"),
                    self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                self._media_max_mb_field.SetFocus()
                return False

        if ready(self, "backup"):
            # Profile backup: both hour fields must hold a whole number of hours —
            # 0 is the documented "every clean close" for the first, while the live
            # interval has no such sentinel (0 would close the session on every
            # poll). Checked whether or not the live option is ticked: a value left
            # in its hidden field is still what Apply would save.
            if parse_hours_field(str(self._close_snapshot_hours_field.GetValue()),
                                 CLOSE_HOURS_MINIMUM) is None:
                self._show_page(self._profile_backup_page)
                # Hidden while "keep no copies" is ticked; it has to be seen to
                # be corrected.
                for control in (self._close_snapshot_hours_label, self._close_snapshot_hours_field):
                    control.Show()
                self._profile_backup_page.Layout()
                wx.MessageBox(
                    self.main_window.i18n.t("invalid_profile_backup_close_hours"),
                    self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                self._show_page(self._profile_backup_page, self._close_snapshot_hours_field)
                return False
            if parse_hours_field(str(self._live_snapshot_hours_field.GetValue()),
                                 LIVE_HOURS_MINIMUM) is None:
                self._show_page(self._profile_backup_page)
                # A hidden field cannot take focus or be corrected: show it.
                for control in (self._live_snapshot_hours_label, self._live_snapshot_hours_field):
                    control.Show()
                self._profile_backup_page.Layout()
                wx.MessageBox(
                    self.main_window.i18n.t("invalid_profile_backup_live_hours"),
                    self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                self._show_page(self._profile_backup_page, self._live_snapshot_hours_field)
                return False

        if ready(self, "sounds"):
            # Sound events: an ENABLED event's override path, if the user set one,
            # must point to a real file. An empty override is always fine — it
            # just means "use the sound pack's own file for this event" (with a
            # further fallback to the default pack), never an error. A disabled
            # event's path is never used, so it's not worth blocking on either.
            # (Enabled state is already live in _pack_event_settings — every
            # toggle writes straight there, there's nothing left to flush.)
            pack_settings = self._pack_event_settings.get(self._current_pack_id, {})
            for idx, (key, _) in enumerate(SOUND_EVENTS):
                cfg = pack_settings.get(key) or {}
                if not sound_event_enabled(cfg, key):
                    continue
                override = (cfg.get("path") or "").strip()
                if override and not os.path.isfile(override):
                    self._notebook.SetSelection(self._notebook.FindPage(self._sound_events_page))
                    self._sound_events_list.SetSelection(idx)
                    self._update_sound_event_path_display()
                    self._sound_event_path_field.SetFocus()
                    wx.MessageBox(
                        self.main_window.i18n.t("invalid_sound_path"),
                        self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                        wx.OK | wx.ICON_ERROR,
                        self,
                    )
                    return False

            # Alert tones: a "Custom" choice must point to a real file.
            last_idx = len(self._alert_choice_keys) - 1
            if self._alert_private_combo.GetSelection() == last_idx:
                path = self._alert_private_custom_field.GetValue().strip()
                if not path or not os.path.isfile(path):
                    self._notebook.SetSelection(self._notebook.FindPage(self._sound_events_page))
                    self._alert_private_custom_field.SetFocus()
                    wx.MessageBox(
                        self.main_window.i18n.t("invalid_sound_path"),
                        self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                        wx.OK | wx.ICON_ERROR,
                        self,
                    )
                    return False
            if self._alert_group_combo.GetSelection() == last_idx:
                path = self._alert_group_custom_field.GetValue().strip()
                if not path or not os.path.isfile(path):
                    self._notebook.SetSelection(self._notebook.FindPage(self._sound_events_page))
                    self._alert_group_custom_field.SetFocus()
                    wx.MessageBox(
                        self.main_window.i18n.t("invalid_sound_path"),
                        self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                        wx.OK | wx.ICON_ERROR,
                        self,
                    )
                    return False

        if ready(self, "audio"):
            # Audio devices: a non-default selection must actually open. Checked
            # last, since output switching happens for real right here (it's the
            # only way to test it) — on failure the device is left on the system
            # default by apply_output_device() itself, so nothing needs undoing,
            # but there's no reason to touch the live output device at all if an
            # earlier, cheaper check is going to fail this validation anyway.
            # Input is a plain open+close test — actually starting to record here
            # would be pointless.
            # Always call apply_output_device() — even when "default" (index 0)
            # is selected — so switching back to the default actually happens
            # live. Guarding this behind "only if a specific device is picked"
            # used to mean picking "default" here only ever updated settings.json
            # (correctly retried on next launch) without ever telling BASS to
            # switch away from whatever non-default device was still active.
            output_sel = self._audio_output_combo.GetSelection()
            output_name = self._audio_output_device_names[output_sel - 1] if output_sel > 0 else ""
            if not self.main_window.sound_system.apply_output_device(output_name):
                self._notebook.SetSelection(self._notebook.FindPage(self._audio_devices_page))
                self._audio_output_combo.SetFocus()
                wx.MessageBox(
                    self.main_window.i18n.t("invalid_audio_output_device"),
                    self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                return False

            effects_sel = self._audio_effects_combo.GetSelection()
            effects_name = self._audio_effects_device_names[effects_sel - 1] if effects_sel > 0 else ""
            if not self.main_window.sound_system.apply_effects_device(effects_name):
                self._notebook.SetSelection(self._notebook.FindPage(self._audio_devices_page))
                self._audio_effects_combo.SetFocus()
                wx.MessageBox(
                    self.main_window.i18n.t("invalid_audio_output_device"),
                    self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                return False

            input_sel = self._audio_input_combo.GetSelection()
            if input_sel > 0:
                input_name = self._audio_input_device_names[input_sel - 1]
                input_index = None
                for idx, name in enumerate_input_devices():
                    if name == input_name:
                        input_index = idx
                        break
                if input_index is None or not test_input_device(input_index):
                    self._notebook.SetSelection(self._notebook.FindPage(self._audio_devices_page))
                    self._audio_input_combo.SetFocus()
                    wx.MessageBox(
                        self.main_window.i18n.t("invalid_audio_input_device"),
                        self.main_window.i18n.t("error").format(app_name=self.main_window.app_name),
                        wx.OK | wx.ICON_ERROR,
                        self,
                    )
                    return False

        return True

    def _on_group_media_type_activated(self, event):
        """Enter on a row toggles its checkbox, matching Space."""
        idx = event.GetIndex()
        if 0 <= idx < self._group_media_types_list.GetItemCount():
            self._group_media_types_list.CheckItem(
                idx, not self._group_media_types_list.IsItemChecked(idx)
            )

    def _on_auto_download_toggle(self, event):
        self._update_auto_download_types_state()
        event.Skip()

    def _update_auto_download_types_state(self):
        """The category list only means something while the auto-download is
        on. Disabled rather than unchecked: the ticks are the user's choice,
        and they have to still be there when the box is ticked again."""
        enabled = self._auto_download_media_check.GetValue()
        self._auto_download_types_label.Enable(enabled)
        self._auto_download_types_list.Enable(enabled)

    def _on_auto_download_type_activated(self, event):
        """Enter on a row toggles its checkbox, matching Space."""
        idx = event.GetIndex()
        if 0 <= idx < self._auto_download_types_list.GetItemCount():
            self._auto_download_types_list.CheckItem(
                idx, not self._auto_download_types_list.IsItemChecked(idx)
            )

    def _selected_auto_download_types(self) -> list:
        """The checked categories, in AUTO_DOWNLOAD_MEDIA_TYPES order."""
        return [
            key for idx, key in enumerate(AUTO_DOWNLOAD_MEDIA_TYPES)
            if self._auto_download_types_list.IsItemChecked(idx)
        ]

    def _load_auto_download_types(self, saved):
        """Check the saved categories.

        A missing or non-list value checks everything — that is the default,
        and it is what a settings.json predating this option looks like.
        Reading that as "nothing selected" would silently stop every media
        download for existing installs. An explicitly empty list is honoured:
        unchecking everything is a legitimate choice, and it is not the same as
        never having chosen. Mirrors core.utils.auto_download_allows().
        """
        if not isinstance(saved, (list, tuple)):
            saved = AUTO_DOWNLOAD_MEDIA_TYPES
        for idx, key in enumerate(AUTO_DOWNLOAD_MEDIA_TYPES):
            self._auto_download_types_list.CheckItem(idx, key in saved)

    def _on_media_type_key_down(self, event):
        """Space toggles the focused checkbox, matching Enter."""
        if event.GetKeyCode() != wx.WXK_SPACE:
            event.Skip()
            return
        lst = event.GetEventObject()
        idx = lst.GetFocusedItem()
        if idx is not None and 0 <= idx < lst.GetItemCount():
            lst.CheckItem(idx, not lst.IsItemChecked(idx))
            # Nothing to refresh here — this list only records a default.

    def _selected_group_media_types(self) -> list:
        """The checked categories, in GROUP_MEDIA_TYPES order."""
        return [
            key for idx, key in enumerate(GROUP_MEDIA_TYPES)
            if self._group_media_types_list.IsItemChecked(idx)
        ]

    def _load_group_media_types(self, saved):
        """Check the saved categories.

        A missing or non-list value checks everything: that is the documented
        default, and it is also what a settings.json written by a build
        predating this option looks like - reading it as "nothing selected"
        would leave the Media tab permanently empty for every existing user.
        An explicitly empty list is honoured, since unchecking everything is a
        choice the user can legitimately make.
        """
        if not isinstance(saved, (list, tuple)):
            saved = GROUP_MEDIA_TYPES
        for idx, key in enumerate(GROUP_MEDIA_TYPES):
            self._group_media_types_list.CheckItem(idx, key in saved)

    def _flag_restart_if_engine_changed(self):
        """The connection engine is read at startup: a new choice needs a restart."""
        engine = engines.engine_at(self._engine_choice.GetSelection())
        if engines.needs_restart(self._loaded_engine, engine):
            self._loaded_engine = engine
            self._restart_required = True

    def _engine_takes_effect_now(self) -> bool:
        """Whether the engine chosen here is the one this process runs on, so a
        connection value may reach it at once. A process on another engine
        must keep its own: _stop_wpp_server() reads wpp_custom_api to tell the
        neonize bridge from a Node, and a client told it was on WPPConnect left
        the bridge running on the shared port when it closed."""
        chosen = engines.engine_at(self._engine_choice.GetSelection())
        return not engines.needs_restart(getattr(self.main_window, "wpp_engine", chosen), chosen)

    def _global_hotkey_changed(self) -> bool:
        """Whether General's global hotkey differs from the stored one."""
        stored = self.main_window.settings.get("general", {}).get("global_hotkey")
        pair = (stored.get("vk", 0), stored.get("mod", 0)) if isinstance(stored, dict) else (0, 0)
        if not pair[0]:
            pair = (0, 0)
        return (self._hotkey_field._vk or 0, self._hotkey_field._mod or 0) != pair

    def _apply_values(self) -> bool:
        """Validate, save, and apply all settings. Returns True on success."""
        # Set where their options are read; a window never opened changed nothing.
        channels_changed = unsaved_mark_changed = sender_numbers_changed = False
        unread_position_changed = False
        reaction_rows_changed = False
        self_reference_changed = vm_mode_changed = False
        if ready(self, "general") and self._global_hotkey_changed():
            # A new global hotkey is checked against every shortcut, which
            # the Shortcuts window holds.
            self._ensure_unit("shortcuts")
        if ready(self, "shortcuts"):
            if not self._validate_shortcut_values():
                return False
        if not self._validate():
            return False
        if ready(self, "advanced"):
            if not self._validate_advanced_values():
                return False
        if ready(self, "transcription") or ready(self, "ai"):
            if not self._validate_automatic_transcription():
                return False

        if ready(self, "ai"):
            if not self._ai_page.apply():
                self._notebook.SetSelection(self._notebook.FindPage(self._ai_page))
                return False

        # Language, updates, account switch, tray icon and the API connection:
        # install-wide, so each only when changed here.
        language_changed = self._apply_install_wide_values()

        if ready(self, "messages"):
            # UI: messages page size
            page_size = read_number(self._messages_page_size_field, 1, MAX_MESSAGES_PAGE_SIZE)
            self.main_window.settings.setdefault("user_interface", {})["messages_page_size"] = page_size

            # UI: Page Up/Page Down jump size (synced to both keys for full compatibility)
            page_jump_size = read_number(self._page_jump_size_field, 1, PAGE_JUMP_MAXIMUM)
            self.main_window.settings.setdefault("user_interface", {})["page_jump_size"] = page_jump_size
            self.main_window.settings.setdefault("user_interface", {})["page_up_down_step"] = page_jump_size

        # Files and saving: which folder a Save As dialog opens on.
        # save_dialog_last_folder is deliberately NOT written here — it is
        # owned by the save dialogs themselves (see
        # save_location.remember_save_dialog_folder), and overwriting it from
        # this dialog would discard the folder the user last actually saved to.
        files_section = self.main_window.settings.setdefault(
            save_location.SECTION, {})
        if ready(self, "storage"):
            files_section[save_location.MODE_KEY] = save_location.mode_from_index(
                self._save_folder_radio.GetSelection())
            files_section[save_location.CUSTOM_KEY] = (
                self._save_folder_custom_field.GetValue() or "").strip()
        if ready(self, "audio"):
            self.main_window.settings.setdefault("general", {})["pasted_audio_as"] = (
                PASTED_AUDIO_MODES[self._pasted_audio_radio.GetSelection()]
            )

        if ready(self, "chats"):
            # UI: focus on open
            focus_on_open = (
                "unread_or_last" if self._focus_unread_or_last_rb.GetValue()
                else "message_field"
            )
            self.main_window.settings.setdefault("user_interface", {})["focus_on_open"] = focus_on_open
            self._save_open_position_options()
            self._save_bookmark_removal_options()

        if ready(self, "interface"):
            self._save_font_scale_options()
            self._save_appearance_options()
            self._save_status_bar_options()

        if ready(self, "audio"):
            # UI: focus when recording a voice message
            voice_record_focus = (
                "discard" if self._voice_focus_discard_rb.GetValue()
                else "send"
            )
            self.main_window.settings.setdefault("user_interface", {})[
                "voice_record_focus"
            ] = voice_record_focus

        if ready(self, "messages"):
            # UI: messages list control type (ListCtrl vs ListBox). The active
            # conversation panel is replaced in-place after settings are persisted,
            # so Apply/OK takes effect immediately without an app restart.
            new_message_list_mode = (
                "listbox" if self._msg_list_mode_listbox_rb.GetValue() else "classic"
            )
        ui_settings = self.main_window.settings.setdefault("user_interface", {})
        old_message_list_mode = ui_settings.get("message_list_mode", "classic")
        if old_message_list_mode == "dataview":
            old_message_list_mode = "listbox"
        old_show_listbox_count = bool(ui_settings.get("show_listbox_item_count", False))
        if ready(self, "messages"):
            new_show_listbox_count = self._show_listbox_count_cb.GetValue()
            ui_settings["message_list_mode"] = new_message_list_mode
            ui_settings["show_listbox_item_count"] = new_show_listbox_count
            self.main_window.settings.setdefault("user_interface", {})[
                "show_typing_row"
            ] = self._show_typing_row_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "read_on_arrival_when_focused"
            ] = self._read_on_arrival_cb.GetValue()
            self._flag_restart_if_wrap_changed()
            self.main_window.settings.setdefault("user_interface", {})[
                "message_field_wrap"
            ] = self._message_field_wrap_cb.GetValue()
        if ready(self, "chats"):
            self.main_window.settings.setdefault("user_interface", {})[
                "show_delivery_status_in_chat_list"
            ] = self._show_delivery_status_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "open_communities_in_panel"
            ] = self._open_communities_in_panel_cb.GetValue()
        old_keep_pinned_order = ui_settings.get("keep_pinned_chat_order", False)
        if ready(self, "chats"):
            self.main_window.settings.setdefault("user_interface", {})[
                "keep_pinned_chat_order"
            ] = self._keep_pinned_order_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                message_drafts.SETTING
            ] = message_drafts.MODES[max(self._message_draft_radio.GetSelection(), 0)]
            self.main_window.settings["user_interface"][
                message_drafts.PERSIST_SETTING
            ] = self._persist_message_drafts_cb.GetValue()
            # At once: turned off, what is on disk goes now, not at next start.
            flush_drafts = getattr(
                getattr(self.main_window, "conversations_panel", None),
                "flush_message_drafts", None)
            if callable(flush_drafts):
                flush_drafts()
        if ready(self, "messages"):
            self.main_window.settings.setdefault("user_interface", {})[
                "preserve_typed_text_as_attachment_caption"
            ] = self._preserve_typed_caption_cb.GetValue()
        if ready(self, "chats"):
            self.main_window.settings.setdefault("user_interface", {})[
                "bulk_action_shortcuts"
            ] = self._bulk_action_shortcuts_cb.GetValue()
        if ready(self, "confirmations"):
            self.main_window.settings.setdefault("user_interface", {})[
                "confirm_mark_all_read"
            ] = self._confirm_mark_all_read_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "confirm_clear_chat"
            ] = self._confirm_clear_chat_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "confirm_delete_chat"
            ] = self._confirm_delete_chat_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "confirm_archive_chat"
            ] = self._confirm_archive_chat_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "confirm_delete_message"
            ] = self._confirm_delete_message_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "confirm_resync_all"
            ] = self._confirm_resync_all_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "confirm_resync_conversation"
            ] = self._confirm_resync_conversation_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "warn_system_audio_recording"
            ] = self._warn_system_audio_cb.GetValue()
        if ready(self, "chats"):
            self.main_window.settings.setdefault("user_interface", {})[
                "space_selects_in_selection_mode"
            ] = self._space_selects_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "escape_clears_selection"
            ] = self._escape_clears_selection_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "escape_clears_filters"
            ] = self._escape_clears_filters_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "escape_clears_message_search"
            ] = self._escape_clears_message_search_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "keep_search_after_open"
            ] = self._keep_search_after_open_cb.GetValue()
        if ready(self, "audio_playback"):
            self.main_window.settings.setdefault("user_interface", {})[
                "auto_play_voice_in_sequence"
            ] = self._auto_play_voice_in_sequence_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "pause_voice_on_record"
            ] = self._pause_voice_on_record_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "auto_focus_next_audio"
            ] = self._auto_focus_next_audio_cb.GetValue()
        if ready(self, "chats"):
            self.main_window.settings.setdefault("user_interface", {})[
                "selected_announcement_position"
            ] = "start" if self._selected_announce_start_rb.GetValue() else "end"
            new_unread_position = (UNREAD_BEFORE if self._unread_position_before_rb.GetValue()
                                   else UNREAD_AFTER)
            # Read before the save below: old_ui_settings is this same dict.
            unread_position_changed = self.main_window.settings.get("user_interface", {}).get(
                "unread_count_position", UNREAD_AFTER) != new_unread_position
            self.main_window.settings.setdefault("user_interface", {})[
                "unread_count_position"
            ] = new_unread_position
        if ready(self, "messages"):
            self.main_window.settings.setdefault("user_interface", {})[
                "show_yesterday_label"
            ] = self._show_yesterday_label_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "show_link_previews"
            ] = self._show_link_previews_cb.GetValue()
            _position, _verbosity = link_preview_style_at(
                self._link_preview_style_choice.GetSelection())
            _ui_settings = self.main_window.settings.setdefault("user_interface", {})
            _ui_settings["link_preview_position"] = _position
            _ui_settings["link_preview_verbosity"] = _verbosity
            self.main_window.settings.setdefault("user_interface", {})[
                "forwarded_prefix_enabled"
            ] = self._forwarded_prefix_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "starred_prefix_enabled"
            ] = self._starred_prefix_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "delete_media_from_phone"
            ] = self._delete_media_default_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "forward_keep_link_preview"
            ] = self._forward_keep_link_preview_cb.GetValue()
        if ready(self, "audio"):
            self.main_window.settings.setdefault("user_interface", {})[
                "forward_voice_as_voice"
            ] = self._forward_voice_as_voice_cb.GetValue()
        if ready(self, "reactions"):
            reaction_rows_changed = bool(self.main_window.settings.get(
                "user_interface", {}).get("reaction_rows_enabled", False)
            ) != self._reaction_rows_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "reaction_rows_enabled"
            ] = self._reaction_rows_cb.GetValue()
            self.main_window.settings.setdefault("reactions", {})[
                "fixed_quick_reactions"
            ] = self._fixed_quick_reactions_cb.GetValue()
            self.main_window.settings.setdefault("reactions", {})[
                "quick_reaction_slots"
            ] = list(self._quick_reaction_slots)
        if ready(self, "messages"):
            self.main_window.settings.setdefault("user_interface", {})[
                "conversation_video_media_viewer_dialog"
            ] = self._conversation_video_media_viewer_dialog_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "status_media_viewer_dialog"
            ] = self._status_media_viewer_dialog_cb.GetValue()
        if ready(self, "audio"):
            # UI: reading voice messages in chats and status
            voice_message_mode = "voice_message" if self._voice_msg_mode_voice_rb.GetValue() else "audio"
        old_vm_mode = self.main_window.settings.get("user_interface", {}).get("voice_message_mode", "voice_message")
        if ready(self, "audio"):
            vm_mode_changed = (old_vm_mode != voice_message_mode)
            self.main_window.settings.setdefault("user_interface", {})[
                "voice_message_mode"
            ] = voice_message_mode
            self.main_window.settings.setdefault("user_interface", {})[
                "enter_transcribes_voice_messages"
            ] = self._enter_transcribes_voice_cb.GetValue()

        if ready(self, "messages"):
            self.main_window.settings.setdefault("user_interface", {})[
                "group_media_default_types"
            ] = self._selected_group_media_types()

            # UI: how to refer to the user's own messages/replies in the messages list
            if self._self_ref_voce_rb.GetValue():
                self_reference_mode = "voce"
            elif self._self_ref_other_rb.GetValue():
                self_reference_mode = "custom"
            else:
                self_reference_mode = "eu"
            self_reference_custom_word = self._self_ref_custom_field.GetValue().strip()
        old_ui_settings = self.main_window.settings.get("user_interface", {})
        if ready(self, "messages"):
            sender_numbers_changed = (
                old_ui_settings.get("hide_unnamed_sender_numbers", False) is True
            ) != self._hide_unnamed_sender_numbers_cb.GetValue()
        if ready(self, "chats"):
            unsaved_mark_changed = (
                bool(old_ui_settings.get("mark_unsaved_contacts", True))
            ) != self._mark_unsaved_contacts_cb.GetValue()
            channels_changed = channels_listed(self.main_window.settings) != self._show_channels_cb.GetValue()
        if ready(self, "messages"):
            self_reference_changed = (
                old_ui_settings.get("self_reference_mode", "eu") != self_reference_mode
                or old_ui_settings.get("self_reference_custom_word", "") != self_reference_custom_word
                or bool(old_ui_settings.get("hide_own_sender_in_message_list", False))
                != self._hide_own_sender_cb.GetValue()
            )
            self.main_window.settings.setdefault("user_interface", {})[
                "self_reference_mode"
            ] = self_reference_mode
            self.main_window.settings.setdefault("user_interface", {})[
                "self_reference_custom_word"
            ] = self_reference_custom_word
            self.main_window.settings.setdefault("user_interface", {})[
                "hide_own_sender_in_message_list"
            ] = self._hide_own_sender_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "hide_unnamed_sender_numbers"
            ] = self._hide_unnamed_sender_numbers_cb.GetValue()
        if ready(self, "chats"):
            self.main_window.settings.setdefault("user_interface", {})[
                "mark_unsaved_contacts"
            ] = self._mark_unsaved_contacts_cb.GetValue()
            self.main_window.settings.setdefault("user_interface", {})[
                "show_channels_in_chat_list"
            ] = self._show_channels_cb.GetValue()

        if ready(self, "accessibility"):
            # Accessibility
            self.main_window.settings.setdefault("accessibility", {})[
                "extended_sr_compat_enabled"
            ] = self._extended_sr_compat_check.GetValue()
            self.main_window.settings.setdefault("accessibility", {})[
                "sapi_fallback_enabled"
            ] = self._sapi_fallback_check.GetValue()
            self.main_window.settings.setdefault("accessibility", {})[
                "speak_in_background"
            ] = self._speak_in_background_check.GetValue()
            self.main_window.settings.setdefault("accessibility", {})[
                "virtual_buffer_enabled"
            ] = self._virtual_buffer_check.GetValue()
            self.main_window.settings.setdefault("accessibility", {})[
                "virtual_buffer_show_toasts"
            ] = self._virtual_buffer_toasts_check.GetValue()

        if ready(self, "sounds"):
            self._sound_event_files.preview.stop()
            self._typing_feedback.apply(self.main_window.settings)
        if ready(self, "speech"):
            # Spoken content: typing/recording announcements
            self.main_window.settings.setdefault("speech_content", {})[
                "announce_typing"
            ] = self._announce_typing_check.GetValue()
            self.main_window.settings.setdefault("speech_content", {})[
                "announce_recording"
            ] = self._announce_recording_check.GetValue()
            self.main_window.settings.setdefault("speech_content", {})[
                "announce_pinned_messages"
            ] = self._announce_pinned_check.GetValue()
            self.main_window.settings.setdefault("speech_content", {})[
                "announce_group_multiple_activity"
            ] = self._announce_group_multiple_check.GetValue()
            self.main_window.settings.setdefault("speech_content", {})[
                "announce_conversations_update_start"
            ] = self._announce_conversations_update_start_check.GetValue()
            self.main_window.settings.setdefault("speech_content", {})[
                "announce_conversations_update_complete"
            ] = self._announce_conversations_update_check.GetValue()
            self.main_window.settings.setdefault("speech_content", {})[
                "announce_sync_progress"
            ] = self._announce_sync_progress_check.GetValue()
            self.main_window.settings.setdefault("speech_content", {})[
                "announce_media_progress"
            ] = self._announce_media_progress_check.GetValue()
            self.main_window.settings.setdefault("speech_content", {})[
                "announce_link_previews"
            ] = self._announce_link_previews_check.GetValue()
            self.main_window.settings.setdefault("speech_content", {})[
                "speak_active_conv_messages"
            ] = self._speak_active_conv_check.GetValue()
            self.main_window.settings.setdefault("speech_content", {})[
                "speak_other_conv_messages"
            ] = self._speak_other_conv_check.GetValue()
            # The open conversation's rows are written again, like for a
            # changed unnamed-sender setting.
            sender_numbers_changed = self._save_message_reading_options() or sender_numbers_changed
        if ready(self, "audio"):
            self.main_window.settings.setdefault("speech_content", {})[
                "silence_while_recording"
            ] = self._silence_while_recording_check.GetValue()

        if ready(self, "connection"):
            # Connection: this account's own port. Server, websocket, key and the
            # custom-API switch are install-wide (_apply_install_wide_values()).
            self._flag_restart_if_engine_changed()
            port = read_number(self._port_field, *PORT_RANGE)
            self.main_window.settings.setdefault("connection", {})["wpp_port"] = port
            if self._engine_takes_effect_now():
                self.main_window.wpp_port = port
        if ready(self, "advanced"):
            # Advanced: the log level (applied now) and the fixed local API port.
            self._apply_advanced_values()

        if ready(self, "audio"):
            # Audio devices — output was already switched live during _validate()
            # (that's the only way to test it); here we just persist the choice
            # and, for input, tell voice-message recording which device to use
            # from now on.
            output_sel = self._audio_output_combo.GetSelection()
            output_name = self._audio_output_device_names[output_sel - 1] if output_sel > 0 else ""
            self.main_window.settings.setdefault("audio_devices", {})["output_device_name"] = output_name

            effects_sel = self._audio_effects_combo.GetSelection()
            effects_name = self._audio_effects_device_names[effects_sel - 1] if effects_sel > 0 else ""
            self.main_window.settings.setdefault("audio_devices", {})["effects_output_device_name"] = effects_name
            self.main_window.sound_system.apply_effects_device(effects_name)

            input_sel = self._audio_input_combo.GetSelection()
            input_name = self._audio_input_device_names[input_sel - 1] if input_sel > 0 else ""
            self.main_window.settings.setdefault("audio_devices", {})["input_device_name"] = input_name
            self.main_window.effective_input_device_name = input_name
            # The devices just applied are an explicit choice: a quick switch
            # (Ctrl+Alt+Shift+H/G) made earlier this session stops overriding them.
            end_session = getattr(self.main_window, "end_session_audio_devices", None)
            if end_session is not None:
                end_session(general=True)

            self.main_window.settings.setdefault("general", {})["noise_reduction_enabled"] = (
                self._noise_reduction_check.GetValue()
            )
            self._save_noise_reducer_device()
            self._save_voice_recording_options()

        if ready(self, "notifications"):
            # Notifications
            self.main_window.settings.setdefault("general", {})["notifications_enabled"] = (
                self._notifications_check.GetValue()
            )
            self.main_window.settings.setdefault("general", {})["notification_content"] = (
                NOTIFICATION_CONTENT_LEVELS[self._notification_content_radio.GetSelection()]
            )
            self.main_window.settings.setdefault("general", {})["group_toast_order"] = (
                GROUP_TOAST_ORDERS[self._group_toast_order_radio.GetSelection()]
            )
            self.main_window.settings.setdefault("general", {})["keep_muted_chats_silent_when_open"] = (
                self._keep_muted_silent_check.GetValue()
            )
            self.main_window.settings.setdefault("general", {})["announce_edited_messages"] = (
                self._announce_edits_check.GetValue()
            )
            self.main_window.settings.setdefault("general", {})["notify_edited_messages"] = (
                self._notify_edits_check.GetValue()
            )
            self.main_window.settings.setdefault("general", {})["notify_reactions"] = (
                self._notify_reactions_check.GetValue()
            )
            self.main_window.settings.setdefault("general", {})["discount_archived_from_unread_badge"] = (
                self._discount_archived_check.GetValue()
            )
            self.main_window.settings.setdefault("general", {})["discount_muted_from_unread_badge"] = (
                self._discount_muted_check.GetValue()
            )
            self.main_window.settings.setdefault("general", {})[TITLE_POSITION_KEY] = (
                TITLE_POSITIONS[max(self._title_position_choice.GetSelection(), 0)]
            )
            self.main_window.settings.setdefault("general", {})[TITLE_UNIT_KEY] = (
                TITLE_UNITS[max(self._title_unit_choice.GetSelection(), 0)]
            )
            self.main_window.settings.setdefault("general", {})["notification_burst_limit"] = (
                self._notification_burst_spin.GetValue()
            )
            # The title and the tray icon follow the two options right away.
            refresh_title = getattr(self.main_window, "_update_title", None)
            if refresh_title is not None:
                refresh_title()

        # Incoming calls live in their own settings namespace so future call
        # options do not overload the unrelated General/notification settings.
        calls = self.main_window.settings.setdefault("calls", {})
        if ready(self, "calls"):
            calls["alerts_enabled"] = self._call_alerts_check.GetValue()
            calls["popup_enabled"] = self._call_popup_check.GetValue()
            calls["announce_participant_joined"] = self._call_joined_check.GetValue()
            calls["announce_participant_left"] = self._call_left_check.GetValue()

        profile_backup = self.main_window.settings.setdefault("profile_backup", {})
        if ready(self, "backup"):
            profile_backup["snapshots_disabled"] = self._no_profile_snapshots_check.GetValue()
            profile_backup["close_snapshot_min_hours"] = parse_hours_field(
                str(self._close_snapshot_hours_field.GetValue()), CLOSE_HOURS_MINIMUM)
            profile_backup["live_snapshot_enabled"] = self._live_snapshot_check.GetValue()
            profile_backup["live_snapshot_interval_hours"] = parse_hours_field(
                str(self._live_snapshot_hours_field.GetValue()), LIVE_HOURS_MINIMUM)
            profile_backup["live_snapshot_confirm"] = self._live_snapshot_confirm_check.GetValue()
        if ready(self, "calls"):
            if not calls["alerts_enabled"]:
                stop_alerts = getattr(self.main_window, "stop_all_incoming_call_alerts", None)
                if stop_alerts is not None:
                    stop_alerts()
            sync_call_bar = getattr(self.main_window, "_sync_incoming_call_bar", None)
            if sync_call_bar is not None:
                sync_call_bar()

        if ready(self, "speech"):
            # Sync/media/auto-offline announcements
            self.main_window.settings.setdefault("general", {})["announce_sync_events"] = (
                self._announce_sync_check.GetValue()
            )

        if ready(self, "general"):
            # Spell checking in the message field. Read live on every keystroke by
            # ConversationsPanel, so this takes effect immediately — no restart,
            # and no need to rebuild the panel's checker here.
            self.main_window.settings.setdefault("general", {})["spell_check_mode"] = (
                SPELL_CHECK_MODES[self._spell_check_radio.GetSelection()]
            )

            # Emoticon -> emoji in the message field; read live, like the above.
            self.main_window.settings.setdefault("general", {})["convert_emoticons"] = (
                self._convert_emoticons_check.GetValue()
            )

            # Unicode folding in searches
            _sel = self._search_norm_radio.GetSelection()
            self.main_window.settings.setdefault("general", {})["search_normalization"] = (
                SEARCH_NORMALIZATION_MODES[
                    _sel if 0 <= _sel < len(SEARCH_NORMALIZATION_MODES) else 0
                ]
            )
            ui_settings_away = self.main_window.settings.setdefault("user_interface", {})
            ui_settings_away["away_enabled"] = self._away_enabled_cb.GetValue()
            ui_settings_away[AWAY_MINUTES_KEY] = self._away_minutes_spin.GetValue()
            ui_settings_away["stay_online_in_background"] = self._stay_online_cb.GetValue()
            sync_presence = getattr(self.main_window, "_sync_online_presence", None)
            if sync_presence is not None:
                sync_presence()
            refresh_away = getattr(self.main_window, "_refresh_away_state", None)
            if refresh_away is not None:
                refresh_away()

        # Autostart
        from autostart import is_autostart_enabled
        if ready(self, "general"):
            new_autostart = self._autostart_check.GetValue()
        current_autostart = is_autostart_enabled()
        if ready(self, "general"):
            if new_autostart != current_autostart:
                # Delegate to main_window so the shared logic lives in one place.
                # _apply_autostart() saves settings and shows confirmation/error dialogs.
                self.main_window._apply_autostart(enable=new_autostart)
                # Resync the checkbox in case _apply_autostart failed and rolled back
                self._autostart_check.SetValue(is_autostart_enabled())

            # whatsapp: link association. The registry is the setting: there is
            # nothing to keep in settings.json that could disagree with it.
            new_links = self._whatsapp_links_check.GetValue()
            if new_links != self._whatsapp_links_registered():
                self.main_window._apply_whatsapp_link_association(enable=new_links)
                self._whatsapp_links_check.SetValue(self._whatsapp_links_registered())

        if ready(self, "audio_playback"):
            # Audio playback speed
            speed_sel = self._audio_speed_combo.GetSelection()
            if speed_sel != wx.NOT_FOUND:
                new_speed = self._AUDIO_SPEED_STEPS[speed_sel]
                self.main_window.settings.setdefault("audio_playback", {})["audio_default_speed"] = new_speed
                # Sync live playback panel so the button label and next playback use the new speed
                cp = getattr(self.main_window, "conversations_panel", None)
                if cp is not None:
                    try:
                        cp._audio_speed_index = speed_sel
                        cp.audio_speed_btn.SetLabel(cp._format_speed(new_speed))
                        # Apply to any audio currently playing
                        if cp._audio_tempo_ctrl is not None:
                            cp._audio_tempo_ctrl.tempo = cp._audio_tempo_map.get(new_speed, 0)
                    except Exception:
                        pass

        if ready(self, "general"):
            # Global hotkey
            self.main_window.set_global_hotkey(self._hotkey_field._vk, self._hotkey_field._mod)

        if ready(self, "sounds"):
            # Sound events / active pack — enabled/path edits are already live in
            # _pack_event_settings (every toggle/keystroke writes straight there).
            self.main_window.settings["sound_events"] = self._pack_event_settings
            self.main_window.settings["active_sound_pack"] = self._current_pack_id
            self.main_window.settings.setdefault("classic_sounds", {})["whatsapp_2016"] = \
                self._classic_sounds_cb.GetValue()

            # Alert tones
            private_choice = self._alert_choice_keys[self._alert_private_combo.GetSelection()]
            group_choice = self._alert_choice_keys[self._alert_group_combo.GetSelection()]
            self.main_window.settings["alert_tones"] = {
                "private": private_choice,
                "private_custom_path": self._alert_private_custom_field.GetValue().strip(),
                "group": group_choice,
                "group_custom_path": self._alert_group_custom_field.GetValue().strip(),
            }
            self.main_window.settings["foreground_sounds"] = {
                "active": self._foreground_sound_choice.choice("active"),
                "other": self._foreground_sound_choice.choice("other"),
            }
        # Per-conversation overrides use resolved paths cached by object identity
        # (see play_background_notification_sound) — a changed alert-tone
        # default should not keep serving a stale cached Sound for "default".
        cache = getattr(self.main_window, "_notification_sound_cache", None)
        if cache is not None:
            cache.clear()

        # Storage
        old_storage = dict(self.main_window.settings.get("storage") or {})
        if ready(self, "storage"):
            self.main_window.settings.setdefault("storage", {}).update({
                "auto_download_media": self._auto_download_media_check.GetValue(),
                "media_max_days": read_number(self._media_max_days_field, *MEDIA_DAYS_RANGE),
                "media_max_mb": read_number(self._media_max_mb_field, *MEDIA_MB_RANGE),
                "probe_video_duration_on_download": self._probe_video_duration_check.GetValue(),
                "retain_group_temporary_messages": self._retain_group_temp_check.GetValue(),
                "auto_download_media_types": self._selected_auto_download_types(),
            })

        if ready(self, "audio_playback"):
            self.main_window.settings.setdefault("audio_playback", {})[
                "mark_audio_played_in_list"
            ] = self._mark_audio_played_check.GetValue()
            self.main_window.settings.setdefault("audio_playback", {})[
                "hide_speed_button"
            ] = self._hide_audio_speed_cb.GetValue()
            self.main_window.settings.setdefault("audio_playback", {})[
                "hide_progress_bar"
            ] = self._hide_audio_progress_cb.GetValue()

        if ready(self, "transcription"):
            # Transcription — the four per-account settings plus the install-wide
            # models folder, which goes to app_settings rather than settings.json.
            self._apply_transcription_values()

        if ready(self, "chat_lock"):
            # Vault policy is persisted inside the encrypted vault token rather
            # than settings.json. Apply it alongside the ordinary settings so
            # Cancel still discards checkbox/timeout edits.
            self._apply_chat_lock_values()

        if ready(self, "shortcuts"):
            # Persist and propagate
            self._apply_shortcut_values()
        self.main_window.save_settings()
        # The virtual buffer's keys follow both its check box and the
        # Keyboard shortcuts page. The dialog can sit on a plain frame.
        sync_buffer_keys = getattr(self.main_window, "_sync_virtual_buffer_hotkeys", None)
        if sync_buffer_keys is not None:
            sync_buffer_keys()
        from core.pinned_chat_order import refresh_after_order_setting_change
        refresh_after_order_setting_change(self.main_window, old_keep_pinned_order)
        if ready(self, "backup"):
            self._offer_to_delete_profile_snapshots()
        # Reload sound objects so per-event enabled/path changes (and the new
        # alert-tone defaults) take effect immediately, without a restart.
        self.main_window.load_sounds()
        # Turning the auto-download on, or ticking another category, fetches
        # that media now rather than at the next sync. Turning it off needs
        # nothing from here: the running sweep reads the setting itself.
        if ready(self, "storage"):
            self.main_window._on_auto_download_settings_changed(
                old_storage, self.main_window.settings["storage"])

        # Reload translations and repaint the already-created UI only when the
        # language actually changed. This includes dynamic rows and modeless
        # call windows, so no application restart is needed.
        if language_changed:
            from core.i18n import I18n
            I18n.invalidate_cache()
            self.main_window.i18n.get_language()
            self.main_window.apply_language_changes()

        cp = getattr(self.main_window, "conversations_panel", None)
        if ready(self, "messages"):
            message_list_mode_changed = new_message_list_mode != old_message_list_mode
            listbox_count_changed = new_show_listbox_count != old_show_listbox_count
            if cp is not None and (message_list_mode_changed or listbox_count_changed):
                cp.apply_message_list_mode(new_message_list_mode)
        # Show or remove the typing row at once if "show typing row" changed;
        # a no-op otherwise (it only writes when the row's text changes).
        if cp is not None and hasattr(cp, "refresh_typing_row"):
            cp.refresh_typing_row()

        # Re-render the open conversation's message list, and the conversation
        # list's last-message previews (which also embed the self-reference
        # word for chats whose last message is our own), so a self-reference
        # change (e.g. "Eu" -> "Você") takes effect immediately instead of
        # only on the next restart.
        # Every chat row says its new-message count, before or after the name
        # (issue 684): a changed position repaints the list at once.
        if (unsaved_mark_changed or channels_changed or unread_position_changed) and not (
                self_reference_changed or vm_mode_changed):
            if cp is not None and getattr(cp, "conversation", None) is not None:
                cp.populate_messages(preserve_focus=True)
            self.main_window._chats_ui_fp = None
            self.main_window.add_chats_to_ui()
        if reaction_rows_changed and not (self_reference_changed or vm_mode_changed or unsaved_mark_changed
                                          or channels_changed or unread_position_changed
                                          or sender_numbers_changed):
            if cp is not None and getattr(cp, "conversation", None) is not None:
                cp.populate_messages(preserve_focus=True)
        if sender_numbers_changed and not (self_reference_changed or vm_mode_changed or unsaved_mark_changed
                                           or channels_changed or unread_position_changed):
            if cp is not None and getattr(cp, "conversation", None) is not None:
                cp.populate_messages(preserve_focus=True)
        if self_reference_changed or vm_mode_changed:
            if cp is not None and getattr(cp, "conversation", None) is not None:
                cp.populate_messages(preserve_focus=True)
            # add_chats_to_ui() skips its rebuild when its content fingerprint
            # (jid/name/unread/last-record-id) is unchanged from the last run —
            # which it is here, since only the self-reference word changed, not
            # any of the fingerprinted fields. Clear it so the previews (which
            # embed that word for chats whose last message is our own) are
            # actually regenerated instead of being served from the stale list.
            # Call add_chats_to_ui() directly rather than set_chats(): the
            # underlying messages/order/names haven't changed (only the
            # pronoun used in previews for our own last messages), so there's
            # no need to pay for set_chats()'s full lid-cache rebuild + name
            # resolution + re-sort over every chat (which freezes the UI for
            # a few seconds) just to refresh some preview strings. This also
            # lets add_chats_to_ui()'s SetItem fast path kick in, updating
            # row text in place instead of tearing down and rebuilding the
            # whole list control.
            self.main_window._chats_ui_fp = None
            self.main_window.add_chats_to_ui()

        if ready(self, "interface"):
            self._apply_font_scale_live()
            self._apply_appearance_live()
            self._apply_status_bar_live()

        return True

    @staticmethod
    def _set_list_column_label(list_ctrl, text):
        """Re-translate a single-column ListCtrl's header. NVDA reads it when
        column headers are announced, and SetItem() on the rows leaves it
        alone. Same `&` stripping as the InsertColumn() that created it, and
        the same wx.ListItem/SetColumn() form conversations.py and
        status_panel.py already use for their own headers."""
        column = wx.ListItem()
        column.SetText(text.replace("&", ""))
        list_ctrl.SetColumn(0, column)

    def show_whatsapp_settings(self):
        """Open on the WhatsApp settings category, with the list focused
        (File > WhatsApp settings)."""
        self._notebook.SetSelection(self._notebook.FindPage(self._whatsapp_page))
        wx.CallAfter(self._notebook.category_list.SetFocus)

    def _show_page(self, page, control=None):
        """Bring `page` into view, whether it is a category of its own or the
        window of a button on one; with `control`, put the focus on it."""
        notebook = self._notebook
        index = notebook.FindPage(page)
        if index != wx.NOT_FOUND:
            notebook.SetSelection(index)
            if control is not None:
                control.SetFocus()
            return
        index, opener = notebook.subpage_of(page)
        if index != wx.NOT_FOUND:
            notebook.SetSelection(index)
            if control is not None:
                wx.CallAfter(opener, control)

    def _sync_spoken_content_button(self):
        """The spoken-content options only apply with extended screen reader
        compatibility, so the button is available only while it is on."""
        self._spoken_content_btn.Enable(self._extended_sr_compat_check.GetValue())

    def _on_extended_sr_compat_toggle(self, event):
        self._sync_spoken_content_button()
        event.Skip()

    def _refresh_search_texts(self):
        """The search field's label, name and results, in the current language."""
        i18n = self.main_window.i18n
        label = i18n.t("settings_search_label")
        self._notebook.set_search_texts(
            label, label.replace("&", ""), i18n.t("settings_search_results_list"),
            i18n.t("settings_search_none"), i18n.t("settings_search_results"),
            i18n.t("settings_search_loading"))

    def _refresh_dialog_labels(self):
        """Update this dialog's own title and notebook tab captions after a language change."""
        if ready(self, "shortcuts"):
            self._refresh_shortcut_labels()
        if ready(self, "advanced"):
            self._refresh_advanced_labels()
        i18n = self.main_window.i18n
        self.SetTitle(i18n.t("settings_title"))
        self._refresh_search_texts()
        # The category and the window exist whether or not they were opened.
        self._notebook.SetPageText(self._notebook.FindPage(self._advanced_page), i18n.t("tab_advanced"))
        self._shortcuts_dialog.SetTitle(i18n.t('tab_shortcuts').replace('&', ''))
        if ready(self, "interface"):
            self._shortcuts_btn.SetLabel(i18n.t('tab_shortcuts'))
        self._notebook.SetPageText(0, i18n.t("tab_general"))
        self._notebook.SetPageText(1, i18n.t("tab_ui"))
        self._notebook.SetPageText(2, i18n.t("tab_accessibility"))
        self._notebook.SetPageText(3, i18n.t("tab_audio"))
        self._notebook.SetPageText(4, i18n.t("tab_event_sounds"))
        self._notebook.SetPageText(5, i18n.t("tab_storage"))
        self._notebook.SetPageText(6, i18n.t("tab_calls"))
        if ready(self, "chats"):
            self._chat_lock_btn.SetLabel(i18n.t("chat_lock_settings_button"))
        self._chat_lock_dialog.SetTitle(i18n.t("locked_chats").replace("&", ""))
        self._notebook.SetPageText(
            self._notebook.FindPage(self._whatsapp_page), i18n.t("wa_settings_dialog_title"))
        if ready(self, "whatsapp"):
            self._whatsapp_privacy_btn.SetLabel(i18n.t("wa_settings_tab_privacy"))
            self._whatsapp_profile_btn.SetLabel(i18n.t("wa_settings_tab_profile"))
        self._notebook.SetPageText(
            self._notebook.FindPage(self._conn_page), i18n.t("tab_connection"))
        if ready(self, "storage"):
            self._profile_backup_btn.SetLabel(i18n.t("tab_profile_backup"))
        if ready(self, "general"):
            self._notifications_btn.SetLabel(i18n.t("general_notifications_button"))
        self._notifications_dialog.SetTitle(
            i18n.t("general_notifications_button").replace("&", ""))
        if ready(self, "interface"):
            self._messages_btn.SetLabel(i18n.t("ui_messages_button"))
        self._messages_dialog.SetTitle(i18n.t("ui_messages_button").replace("&", ""))
        if ready(self, "interface"):
            self._reactions_btn.SetLabel(i18n.t("tab_reactions"))
        self._reactions_dialog.SetTitle(i18n.t("tab_reactions").replace("&", ""))
        if ready(self, "interface"):
            self._chats_btn.SetLabel(i18n.t("ui_chats_button"))
        self._chats_dialog.SetTitle(i18n.t("ui_chats_button").replace("&", ""))
        if ready(self, "interface"):
            self._confirmations_btn.SetLabel(i18n.t("customization_confirmations"))
        self._confirmations_dialog.SetTitle(
            i18n.t("customization_confirmations").replace("&", ""))
        self._backup_dialog.SetTitle(i18n.t("tab_profile_backup").replace("&", ""))

        if ready(self, "accessibility"):
            self._spoken_content_btn.SetLabel(i18n.t("tab_speech_content"))
        self._speech_dialog.SetTitle(i18n.t("tab_speech_content").replace("&", ""))
        if ready(self, "audio"):
            self._audio_playback_btn.SetLabel(i18n.t("tab_audio_playback"))
        self._audio_dialog.SetTitle(i18n.t("tab_audio_playback").replace("&", ""))
        self._whatsapp_privacy_dialog.SetTitle(
            i18n.t("wa_settings_tab_privacy").replace("&", ""))
        self._whatsapp_profile_dialog.SetTitle(
            i18n.t("wa_settings_tab_profile").replace("&", ""))
        if ready(self, "ai"):
            self._ai_page.refresh_labels()
        self._notebook.SetPageText(self._notebook.FindPage(self._ai_holder), i18n.t("tab_ai_accessibility"))
        # Transcription is appended after the conditional "Locked chats" tab
        # and the AI tab, so its index is 15 or 16 depending on whether the
        # former is shown — looked up rather than hardcoded, the same way the
        # page-changed handler finds it.
        self._notebook.SetPageText(
            self._notebook.FindPage(self._transcription_holder),
            i18n.t("tab_transcription"),
        )
        if ready(self, "chat_lock"):
            self._chat_lock_intro.SetLabel(i18n.t("chat_lock_settings_intro"))
            self._chat_lock_unlock_btn.SetLabel(
                i18n.t("chat_lock_settings_unlock")
            )
            self._chat_lock_show_navigation_check.SetLabel(
                i18n.t("chat_lock_show_navigation")
            )
            selected_timeout = self._selected_chat_lock_timeout_minutes()
            self._chat_lock_timeout_label.SetLabel(
                i18n.t("chat_lock_timeout_label")
            )
            self._chat_lock_timeout_choice.SetName(
                i18n.t("chat_lock_timeout_label")
            )
            self._chat_lock_timeout_choice.Clear()
            self._chat_lock_timeout_choice.AppendItems(
                self._chat_lock_timeout_labels()
            )
            self._set_chat_lock_timeout_minutes(selected_timeout)
            self._chat_lock_change_pin_btn.SetLabel(
                i18n.t("chat_lock_change_pin")
            )
            self._chat_lock_change_reveal_btn.SetLabel(
                i18n.t("chat_lock_settings")
            )
            self._load_chat_lock_values()
        if ready(self, "reactions"):
            self._fixed_quick_reactions_cb.SetLabel(i18n.t("reactions_fixed_label"))
            self._reaction_rows_cb.SetLabel(i18n.t("ui_reaction_rows_label"))
            self._quick_reaction_slots_label.SetLabel(i18n.t("reactions_slots_label"))
            self._set_list_column_label(
                self._quick_reaction_slots_list, i18n.t("reactions_slots_column")
            )
            self._fill_quick_reaction_slots()
            self._reset_quick_reactions_btn.SetLabel(i18n.t("reactions_reset_button"))
        if ready(self, "backup"):
            self._no_profile_snapshots_check.SetLabel(i18n.t("profile_backup_disabled_label"))
            self._close_snapshot_hours_label.SetLabel(i18n.t("profile_backup_close_hours_label"))
            self._live_snapshot_check.SetLabel(i18n.t("profile_backup_live_label"))
            self._live_snapshot_hours_label.SetLabel(i18n.t("profile_backup_live_hours_label"))
            self._live_snapshot_confirm_check.SetLabel(i18n.t("profile_backup_live_confirm_label"))
        if ready(self, "audio"):
            self._audio_input_label.SetLabel(i18n.t("audio_input_device_label"))
            self._audio_output_label.SetLabel(i18n.t("audio_output_device_label"))
            self._audio_effects_label.SetLabel(i18n.t("audio_effects_output_device_label"))
            self._reload_audio_device_choices()
            self._noise_reduction_check.SetLabel(i18n.t("noise_reduction_label"))
            self._relabel_noise_reducer_button()
            self._relabel_voice_recording_options()
        if ready(self, "notifications"):
            self._notifications_check.SetLabel(i18n.t("notifications_label"))
            self._notification_content_radio.SetLabel(i18n.t("notification_content_label"))
            for _i, _key in enumerate(NOTIFICATION_CONTENT_LABEL_KEYS):
                self._notification_content_radio.SetItemLabel(_i, i18n.t(_key))
            self._group_toast_order_radio.SetLabel(i18n.t("group_toast_order_label"))
            for _i, _key in enumerate(GROUP_TOAST_ORDER_LABEL_KEYS):
                self._group_toast_order_radio.SetItemLabel(_i, i18n.t(_key))
        if ready(self, "calls"):
            self._call_alerts_check.SetLabel(i18n.t("calls_alerts_enabled_label"))
            self._call_popup_check.SetLabel(i18n.t("calls_popup_enabled_label"))
            self._call_joined_check.SetLabel(i18n.t("calls_announce_joined_label"))
            self._call_left_check.SetLabel(i18n.t("calls_announce_left_label"))
            self._call_audio_settings_button.SetLabel(i18n.t("calls_audio_settings_button"))
            self._call_video_settings_button.SetLabel(i18n.t("calls_video_settings_button"))
            self._call_translation_settings_button.SetLabel(i18n.t("call_translation_options"))
            self._relabel_neteq_component_button()
        if ready(self, "notifications"):
            self._keep_muted_silent_check.SetLabel(i18n.t("keep_muted_chats_silent_when_open_label"))
            self._announce_edits_check.SetLabel(i18n.t("announce_edited_messages_label"))
            self._notify_edits_check.SetLabel(i18n.t("notify_edited_messages_label"))
            self._notify_reactions_check.SetLabel(i18n.t("notify_reactions_label"))
            self._discount_archived_check.SetLabel(i18n.t("discount_archived_from_unread_badge_label"))
            self._discount_muted_check.SetLabel(i18n.t("discount_muted_from_unread_badge_label"))
            self._title_position_label.SetLabel(i18n.t("window_title_position_label"))
            self._title_unit_label.SetLabel(i18n.t("window_title_unit_label"))
            for choice, keys in (
                (self._title_position_choice,
                 ("window_title_position_after", "window_title_position_before")),
                (self._title_unit_choice,
                 ("window_title_unit_chats", "window_title_unit_messages")),
            ):
                selection = choice.GetSelection()
                choice.SetItems([i18n.t(k) for k in keys])
                choice.SetSelection(max(selection, 0))
            self._notification_burst_label.SetLabel(i18n.t("notification_burst_limit_label"))
        if ready(self, "speech"):
            self._announce_sync_check.SetLabel(i18n.t("announce_sync_events_label"))
        if ready(self, "general"):
            self._away_enabled_cb.SetLabel(i18n.t("ui_away_enabled"))
            self._away_minutes_label.SetLabel(i18n.t("ui_away_minutes_label"))
            self._stay_online_cb.SetLabel(i18n.t("ui_stay_online_in_background"))
            self._spell_check_radio.SetLabel(i18n.t("spell_check_label"))
            for _i, _key in enumerate((
                "spell_check_mode_windows",
                "spell_check_mode_on",
                "spell_check_mode_off",
            )):
                self._spell_check_radio.SetItemLabel(_i, i18n.t(_key))
            self._convert_emoticons_check.SetLabel(i18n.t("convert_emoticons_label"))
            self._search_norm_radio.SetLabel(i18n.t("search_normalization_label"))
            for _i, _key in enumerate((
                "search_normalization_off",
                "search_normalization_nfd",
                "search_normalization_nfkd",
            )):
                self._search_norm_radio.SetItemLabel(_i, i18n.t(_key))
        if ready(self, "storage"):
            self._save_folder_radio.SetLabel(i18n.t("save_folder_mode_label"))
        if ready(self, "audio"):
            self._pasted_audio_radio.SetLabel(i18n.t("pasted_audio_label"))
            self._pasted_audio_radio.SetItemLabel(0, i18n.t("pasted_audio_as_audio"))
            self._pasted_audio_radio.SetItemLabel(1, i18n.t("pasted_audio_as_document"))
        if ready(self, "storage"):
            for _i, _key in enumerate((
                "save_folder_mode_last",
                "save_folder_mode_downloads",
                "save_folder_mode_custom",
            )):
                self._save_folder_radio.SetItemLabel(_i, i18n.t(_key))
            self._save_folder_custom_label.SetLabel(i18n.t("save_folder_custom_label"))
            self._save_folder_browse_btn.SetLabel(i18n.t("save_folder_browse_btn"))
        if ready(self, "general"):
            self._autostart_check.SetLabel(i18n.t("autostart_label"))
            self._whatsapp_links_check.SetLabel(i18n.t("whatsapp_links_label"))
        if ready(self, "notifications"):
            self._tray_icon_check.SetLabel(i18n.t("tray_show_icon"))
        if ready(self, "general"):
            self._updates_check.SetLabel(i18n.t("updates_label"))
            self._alpha_updates_check.SetLabel(i18n.t("alpha_updates_label"))
            self._background_updates_check.SetLabel(i18n.t("background_updates_label"))
            self._update_on_exit_check.SetLabel(i18n.t("update_on_exit_label"))
            self._close_action_label.SetLabel(i18n.t("close_action_label"))
            selection = self._close_action_choice.GetSelection()
            self._close_action_choice.SetItems(self._close_action_items())
            self._close_action_choice.SetSelection(max(selection, 0))
            self._update_ready_label.SetLabel(i18n.t("update_ready_action_label"))
            selection = self._update_ready_choice.GetSelection()
            self._update_ready_choice.SetItems([i18n.t("update_ready_action_ask"),
                                                i18n.t("update_ready_action_notify")])
            self._update_ready_choice.SetSelection(max(selection, 0))
            self._alpha_updates_check.SetToolTip(i18n.t("alpha_updates_tooltip"))
            self._language_label.SetLabel(i18n.t("language_label"))
            self._switch_behavior_box.SetLabel(i18n.t("acc_switch_behavior_label"))
            self._switch_behavior_single_rb.SetLabel(i18n.t("acc_switch_behavior_single"))
            self._switch_behavior_keep_open_rb.SetLabel(i18n.t("acc_switch_behavior_keep_open"))
        if ready(self, "messages"):
            self._messages_page_size_label.SetLabel(i18n.t("ui_messages_page_size_label"))
            self._page_jump_size_label.SetLabel(i18n.t("ui_page_jump_size_label"))
        if ready(self, "accessibility"):
            self._extended_sr_compat_check.SetLabel(i18n.t("accessibility_extended_sr_compat_label"))
            self._sapi_fallback_check.SetLabel(i18n.t("accessibility_sapi_fallback_label"))
            self._speak_in_background_check.SetLabel(i18n.t("accessibility_speak_in_background_label"))
            self._virtual_buffer_check.SetLabel(i18n.t("accessibility_virtual_buffer_label"))
            self._virtual_buffer_toasts_check.SetLabel(
                i18n.t("accessibility_virtual_buffer_toasts_label"))
        if ready(self, "storage"):
            self._probe_video_duration_check.SetLabel(i18n.t("probe_video_duration_on_download_label"))
            self._retain_group_temp_check.SetLabel(i18n.t("retain_group_temporary_messages_label"))
            self._media_cleanup_btn.SetLabel(i18n.t("cleanup_open_button"))
            self._storage_manager_btn.SetLabel(i18n.t("storage_manager_open"))
        if ready(self, "chats"):
            self._focus_box.SetLabel(i18n.t("ui_focus_label"))
            self._focus_message_field_rb.SetLabel(i18n.t("ui_focus_message_field"))
            self._focus_unread_or_last_rb.SetLabel(i18n.t("ui_focus_unread_or_last"))
            self._relabel_open_position_options()
            self._relabel_bookmark_removal_options()
        if ready(self, "interface"):
            self._remove_shortcuts_check.SetLabel(i18n.t("ui_remove_button_shortcuts_label"))
            self._start_hidden_check.SetLabel(i18n.t("start_hidden_label"))
            self._relabel_font_scale_options()
            self._relabel_appearance_options()
            self._relabel_status_bar_options()
        if ready(self, "audio"):
            self._voice_focus_box.SetLabel(i18n.t("ui_voice_record_focus_label"))
            self._voice_focus_send_rb.SetLabel(i18n.t("ui_voice_record_focus_send"))
            self._voice_focus_discard_rb.SetLabel(i18n.t("ui_voice_record_focus_discard"))
        if ready(self, "messages"):
            self._msg_list_mode_box.SetLabel(i18n.t("ui_message_list_mode_label"))
            self._msg_list_mode_classic_rb.SetLabel(i18n.t("ui_message_list_mode_classic"))
            self._msg_list_mode_listbox_rb.SetLabel(i18n.t("ui_message_list_mode_listbox"))
            self._show_listbox_count_cb.SetLabel(i18n.t("ui_show_listbox_item_count"))
            self._show_typing_row_cb.SetLabel(i18n.t("ui_show_typing_row"))
            self._read_on_arrival_cb.SetLabel(i18n.t("ui_read_on_arrival_when_focused"))
            self._message_field_wrap_cb.SetLabel(i18n.t("ui_message_field_wrap"))
            self._self_ref_box.SetLabel(i18n.t("ui_self_reference_label"))
            # Keys of their own: the plain words are what messages say for me.
            self._self_ref_eu_rb.SetLabel(i18n.t("ui_self_reference_eu_option"))
            self._self_ref_voce_rb.SetLabel(i18n.t("ui_self_reference_voce_option"))
            self._self_ref_other_rb.SetLabel(i18n.t("ui_self_reference_other"))
            self._self_ref_custom_label.SetLabel(i18n.t("ui_self_reference_custom_label"))
            self._relabel_copy_format_options()
            self._hide_own_sender_cb.SetLabel(i18n.t("ui_hide_own_sender_in_message_list"))
        if ready(self, "chats"):
            self._mark_unsaved_contacts_cb.SetLabel(i18n.t("ui_mark_unsaved_contacts"))
        if ready(self, "messages"):
            self._hide_unnamed_sender_numbers_cb.SetLabel(i18n.t("ui_hide_unnamed_sender_numbers"))
            self._hide_unnamed_sender_numbers_cb.SetHelpText(i18n.t("ui_hide_unnamed_sender_numbers_help"))
        if ready(self, "chats"):
            self._show_delivery_status_cb.SetLabel(i18n.t("ui_show_delivery_status_in_chat_list"))
            self._open_communities_in_panel_cb.SetLabel(i18n.t("ui_open_communities_in_panel"))
            self._keep_pinned_order_cb.SetLabel(i18n.t("ui_keep_pinned_chat_order"))
            self._show_channels_cb.SetLabel(i18n.t("ui_show_channels_in_chat_list"))
            self._message_draft_radio.SetLabel(i18n.t("ui_message_draft_label"))
            for _i, _key in enumerate(("ui_message_draft_keep_in_field",
                                       "ui_message_draft_per_conversation",
                                       "ui_message_draft_discard")):
                self._message_draft_radio.SetItemLabel(_i, i18n.t(_key))
            self._persist_message_drafts_cb.SetLabel(i18n.t("ui_persist_message_drafts"))
        if ready(self, "messages"):
            self._show_link_previews_cb.SetLabel(i18n.t("ui_show_link_previews_label"))
            self._link_preview_style_label.SetLabel(i18n.t("ui_link_preview_style_label"))
            _selection = self._link_preview_style_choice.GetSelection()
            self._link_preview_style_choice.SetItems(self._link_preview_style_items())
            self._link_preview_style_choice.SetSelection(max(_selection, 0))
            self._show_yesterday_label_cb.SetLabel(i18n.t("ui_show_yesterday_label"))
            self._forwarded_prefix_cb.SetLabel(i18n.t("ui_forwarded_prefix_label"))
            self._starred_prefix_cb.SetLabel(i18n.t("ui_starred_prefix_label"))
            self._delete_media_default_cb.SetLabel(i18n.t("ui_delete_media_default_label"))
            self._forward_keep_link_preview_cb.SetLabel(
                i18n.t("ui_forward_keep_link_preview_label"))
        if ready(self, "audio"):
            self._forward_voice_as_voice_cb.SetLabel(i18n.t("ui_forward_voice_as_voice"))
        if ready(self, "messages"):
            self._conversation_video_media_viewer_dialog_cb.SetLabel(
                i18n.t("ui_conversation_video_media_viewer_dialog_label")
            )
            self._status_media_viewer_dialog_cb.SetLabel(i18n.t("ui_status_media_viewer_dialog_label"))
            self._group_media_types_label.SetLabel(
                i18n.t("ui_group_media_default_types_label")
            )
            self._set_list_column_label(
                self._group_media_types_list, i18n.t("ui_group_media_default_types_label")
            )
            for _idx, _key in enumerate(GROUP_MEDIA_TYPES):
                self._group_media_types_list.SetItem(
                    _idx, 0, i18n.t(f"group_media_type_{_key}")
                )
        if ready(self, "audio_playback"):
            self._mark_audio_played_check.SetLabel(
                i18n.t("audio_mark_played_in_list_label")
            )
        if ready(self, "storage"):
            self._auto_download_types_label.SetLabel(
                i18n.t("storage_auto_download_media_types_label")
            )
            self._set_list_column_label(
                self._auto_download_types_list, i18n.t("storage_auto_download_media_types_label")
            )
            for _idx, _key in enumerate(AUTO_DOWNLOAD_MEDIA_TYPES):
                self._auto_download_types_list.SetItem(
                    _idx, 0, i18n.t(f"group_media_type_{_key}")
                )
        if ready(self, "audio"):
            self._voice_msg_mode_box.SetLabel(i18n.t("ui_voice_message_mode_label"))
            self._voice_msg_mode_audio_rb.SetLabel(i18n.t("ui_voice_message_mode_audio"))
            self._voice_msg_mode_voice_rb.SetLabel(i18n.t("ui_voice_message_mode_voice_message"))
            self._enter_transcribes_voice_cb.SetLabel(i18n.t("ui_enter_transcribes_voice"))
        if ready(self, "messages"):
            self._preserve_typed_caption_cb.SetLabel(i18n.t("ui_preserve_typed_text_as_caption"))
        if ready(self, "chats"):
            self._persist_message_drafts_cb.SetLabel(i18n.t("ui_persist_message_drafts"))
            self._bulk_action_shortcuts_cb.SetLabel(i18n.t("ui_bulk_action_shortcuts"))
        if ready(self, "confirmations"):
            self._confirm_mark_all_read_cb.SetLabel(i18n.t("ui_confirm_mark_all_read"))
            self._confirm_resync_all_cb.SetLabel(i18n.t("ui_confirm_resync_all"))
            self._confirm_resync_conversation_cb.SetLabel(i18n.t("ui_confirm_resync_conversation"))
            self._confirm_clear_chat_cb.SetLabel(i18n.t("ui_confirm_clear_chat"))
            self._confirm_delete_chat_cb.SetLabel(i18n.t("ui_confirm_delete_chat"))
            self._confirm_archive_chat_cb.SetLabel(i18n.t("ui_confirm_archive_chat"))
            self._confirm_delete_message_cb.SetLabel(i18n.t("ui_confirm_delete_message"))
            self._warn_system_audio_cb.SetLabel(i18n.t("ui_warn_system_audio_recording"))
        if ready(self, "chats"):
            self._space_selects_cb.SetLabel(i18n.t("ui_space_selects_in_selection_mode"))
            self._escape_clears_selection_cb.SetLabel(i18n.t("ui_escape_clears_selection"))
            self._escape_clears_filters_cb.SetLabel(i18n.t("ui_escape_clears_filters"))
            self._escape_clears_message_search_cb.SetLabel(
                i18n.t("ui_escape_clears_message_search"))
            self._keep_search_after_open_cb.SetLabel(i18n.t("ui_keep_search_after_open"))
        if ready(self, "audio_playback"):
            self._auto_play_voice_in_sequence_cb.SetLabel(i18n.t("ui_auto_play_voice_in_sequence"))
            self._pause_voice_on_record_cb.SetLabel(i18n.t("ui_pause_voice_on_record"))
            self._auto_focus_next_audio_cb.SetLabel(i18n.t("ui_auto_focus_next_audio"))
            self._hide_audio_speed_cb.SetLabel(i18n.t("audio_hide_speed_button"))
            self._hide_audio_progress_cb.SetLabel(i18n.t("audio_hide_progress_bar"))
        if ready(self, "chats"):
            self._selected_announce_box.SetLabel(i18n.t("ui_selected_announce_position_label"))
            self._selected_announce_start_rb.SetLabel(i18n.t("ui_selected_announce_position_start"))
            self._selected_announce_end_rb.SetLabel(i18n.t("ui_selected_announce_position_end"))
            self._unread_position_box.SetLabel(i18n.t("ui_unread_position_label"))
            self._unread_position_after_rb.SetLabel(i18n.t("ui_unread_position_after"))
            self._unread_position_before_rb.SetLabel(i18n.t("ui_unread_position_before"))
        if ready(self, "speech"):
            self._relabel_message_reading_options()
            self._announce_typing_check.SetLabel(i18n.t("speech_announce_typing_label"))
            self._announce_recording_check.SetLabel(i18n.t("speech_announce_recording_label"))
            self._announce_pinned_check.SetLabel(i18n.t("speech_announce_pinned_label"))
            self._announce_group_multiple_check.SetLabel(
                i18n.t("speech_announce_group_multiple_label")
            )
            self._announce_conversations_update_start_check.SetLabel(
                i18n.t("speech_announce_conversations_update_start_label")
            )
            self._announce_conversations_update_check.SetLabel(
                i18n.t("speech_announce_conversations_update_label")
            )
            self._announce_sync_progress_check.SetLabel(i18n.t("speech_announce_sync_progress_label"))
            self._announce_media_progress_check.SetLabel(i18n.t("speech_announce_media_progress_label"))
            self._announce_link_previews_check.SetLabel(i18n.t("speech_announce_link_previews_label"))
            self._speak_active_conv_check.SetLabel(i18n.t("speech_speak_active_conv_label"))
            self._speak_other_conv_check.SetLabel(i18n.t("speech_speak_other_conv_label"))
        if ready(self, "audio"):
            self._silence_while_recording_check.SetLabel(i18n.t("speech_silence_while_recording_label"))
        if ready(self, "general"):
            self._hotkey_label.SetLabel(i18n.t("global_hotkey_label"))
            self._hotkey_field.SetAccessibleName(i18n.t("global_hotkey_label"))
            self._hotkey_field.SetHint(i18n.t("global_hotkey_hint"))
        self._ok_btn.SetLabel(i18n.t("ok"))
        self._cancel_btn.SetLabel(i18n.t("cancel"))
        self._apply_btn.SetLabel(i18n.t("apply"))
        if ready(self, "audio_playback"):
            self._audio_speed_label.SetLabel(i18n.t("audio_speed_label"))
        if ready(self, "connection"):
            self._custom_api_check.SetLabel(i18n.t("connection_custom_api_label"))
            engine_picker.relabel(self._engine_label, self._engine_choice,
                                  self._engine_hint, i18n)
            self._server_label.SetLabel(i18n.t("connection_server_label"))
            self._ws_server_label.SetLabel(i18n.t("connection_ws_server_label"))
            self._port_label.SetLabel(i18n.t("wpp_port_label"))
            self._api_key_label.SetLabel(i18n.t("connection_api_key_label"))

        if ready(self, "sounds"):
            # Sound events tab
            self._sound_pack_label.SetLabel(i18n.t("sound_pack_label"))
            self._import_folder_btn.SetLabel(i18n.t("import_sound_pack_folder_button"))
            self._import_zip_btn.SetLabel(i18n.t("import_sound_pack_zip_button"))
            self._typing_feedback.relabel()
            self._sound_event_files.relabel()
            self._classic_sounds_cb.SetLabel(i18n.t("sound_classic_2016_label"))
            self._classic_sounds_note.SetLabel(i18n.t("sound_classic_2016_unavailable"))
            if not self._classic_sounds_cb.IsEnabled():
                self._classic_sounds_cb.SetToolTip(i18n.t("sound_classic_2016_unavailable"))
        packs = self.main_window._sound_packs
        if ready(self, "sounds"):
            pack_sel = self._sound_pack_combo.GetSelection()
            self._sound_pack_combo.Set([
                i18n.t("sound_pack_default_label") if pid == DEFAULT_PACK_ID else packs[pid]["name"]
                for pid in self._sound_pack_ids
            ])
            self._sound_pack_combo.SetSelection(pack_sel if pack_sel != wx.NOT_FOUND else 0)
            self._sound_events_list_label.SetLabel(i18n.t("sound_events_list_label"))
            self._sound_event_path_label.SetLabel(i18n.t("sound_event_path_label"))
            self._activate_all_btn.SetLabel(i18n.t("activate_all_sounds"))
            self._deactivate_all_btn.SetLabel(i18n.t("deactivate_all_sounds"))
            cur_event_sel = self._sound_events_list.GetSelection()
            settings_for_pack = self._pack_event_settings.get(self._current_pack_id, {})
            self._sound_events_list.Set([
                self._sound_event_label(key, sound_event_enabled(settings_for_pack.get(key), key))
                for key, _default_filename in SOUND_EVENTS
            ])
            if cur_event_sel != wx.NOT_FOUND:
                self._sound_events_list.SetSelection(cur_event_sel)

            # Alert tones tab
            self._alert_private_label.SetLabel(i18n.t("alert_tone_private_label"))
            self._alert_group_label.SetLabel(i18n.t("alert_tone_group_label"))
            self._alert_private_custom_label.SetLabel(i18n.t("alert_tone_custom_path_label"))
            self._alert_group_custom_label.SetLabel(i18n.t("alert_tone_custom_path_label"))
            self._alert_private_browse_btn.SetLabel(browse_label(i18n))
            self._alert_group_browse_btn.SetLabel(browse_label(i18n))
            self._reload_alert_tone_choices()
            self._foreground_sound_choice.relabel(virtual_buffer=_virtual_buffer_selected(self))

        if ready(self, "storage"):
            # Storage tab
            self._auto_download_media_check.SetLabel(i18n.t("auto_download_media_label"))
            self._media_max_days_label.SetLabel(i18n.t("media_max_days_label"))
            self._media_max_mb_label.SetLabel(i18n.t("media_max_mb_label"))
        if ready(self, "sounds"):
            self._alert_private_preview.refresh_label()
            self._alert_group_preview.refresh_label()

        if ready(self, "audio_playback"):
            # Regenerate speed labels — decimal separator may have changed with language
            cur_sel = self._audio_speed_combo.GetSelection()
            self._audio_speed_combo.Clear()
            for s in self._AUDIO_SPEED_STEPS:
                self._audio_speed_combo.Append(self._format_speed(s))
            self._audio_speed_combo.SetSelection(cur_sel if cur_sel != wx.NOT_FOUND else 0)

        if ready(self, "transcription"):
            # Transcription tab — sizes carry the decimal separator too, and the
            # language list is ordered by the interface language that just changed.
            self._refresh_transcription_labels()

    # ── Event handlers ───────────────────────────────────────────────────────

    def _sync_listbox_count_visibility(self):
        """Show the item-count option only when List box mode is selected."""
        show = self._msg_list_mode_listbox_rb.GetValue()
        self._show_listbox_count_cb.Show(show)
        self._ui_page.Layout()
        # The page scrolls: what it scrolls over just changed height.
        self._ui_page.FitInside()
        self.Layout()

    def _on_message_list_mode_toggle(self, event):
        self._sync_listbox_count_visibility()
        event.Skip()

    def _stop_alert_previews(self):
        if not ready(self, "sounds"):
            return
        self._sound_event_files.preview.stop()
        self._alert_private_preview.stop()
        self._alert_group_preview.stop()
        pending = getattr(self, "_alert_path_check", None)
        if pending is not None:
            pending.Stop()

    def _on_ok(self, event):
        self._stop_unit_loading()
        applied = self._apply_values()
        if applied:
            self._stop_alert_previews()
            self._maybe_warn_restart_required()
            self.EndModal(wx.ID_OK)
        else:
            self._resume_unit_loading()

    def _on_cancel(self, event):
        self._stop_unit_loading()
        self._stop_alert_previews()
        self.EndModal(wx.ID_CANCEL)

    def _on_apply(self, event):
        self._stop_unit_loading()
        applied = self._apply_values()
        if applied:
            # An invalid interval revealed its field even with the option
            # off (_validate()); once the value is fixed, hide it again.
            if ready(self, "backup"):
                self._update_live_snapshot_fields()
            self._loading_values = True
            self._refresh_dialog_labels()
            self._loading_values = False
            self._maybe_warn_restart_required()
            self._dirty = False
            # Hiding the focused button would leave Windows to pick where the
            # focus goes; OK is the button beside it.
            if wx.Window.FindFocus() is self._apply_btn:
                self._ok_btn.SetFocus()
            self._apply_btn.Hide()
            # The notebook keeps its size, so the pages' own sizers would not
            # recalculate on their own: a checkbox whose label got longer in
            # the new language would stay at its old width, visibly cut off.
            for _page in range(self._notebook.GetPageCount()):
                self._notebook.GetPage(_page).Layout()
            self.Layout()
        self._resume_unit_loading()

    def _on_away_enabled_toggle(self, event=None):
        """The minutes only matter while away mode is on."""
        self._away_minutes_spin.Enable(self._away_enabled_cb.GetValue())
        self._mark_dirty(event)

    def _mark_dirty(self, event=None):
        """Show the Apply button the moment any setting actually changes,
        instead of leaving it visible unconditionally — reported live as
        confusing since it never went away even with nothing to apply.

        Bound once at the dialog level (see __init__) so it catches every
        checkbox/radio/combo/choice/text control anywhere in the dialog via wx's
        normal command-event propagation, rather than wiring a per-control
        handler. A handful of controls already had their own dedicated
        handler (_on_self_reference_toggle, _on_custom_api_toggle,
        _on_call_alerts_toggle, _on_alert_choice_changed,
        _on_sound_pack_selected, _on_sound_event_path_changed) — an
        unhandled wx.CommandEvent propagates to the parent automatically,
        but one a lower-level handler actually processes does NOT unless
        that handler calls event.Skip(), so those six now do just to let
        this one still fire after them. A few settings changes never fire
        any of the bound event types at all (toggling a sound event
        enabled/disabled, "activate/deactivate all", importing a sound
        pack) — those call this directly instead.

        Guarded by _loading_values: _load_values() populates every control
        from the current settings when the dialog opens (and _on_apply()
        re-syncs labels afterwards), and wx.TextCtrl.SetValue() — unlike the
        CheckBox/RadioButton/ComboBox setters — does fire wx.EVT_TEXT, which
        would otherwise mark the dialog dirty before the user touched
        anything.
        """
        if event is not None:
            event.Skip()
        if self._loading_values or self._dirty:
            return
        self._dirty = True
        self._apply_btn.Show()
        self.Layout()

    def _flag_restart_if_wrap_changed(self):
        """The message field's style is fixed when the panel is built, so a
        change of the wrap option needs a restart."""
        old = self.main_window.settings.get("user_interface", {}).get(
            "message_field_wrap", False)
        if bool(old) != self._message_field_wrap_cb.GetValue():
            self._restart_required = True

    def _maybe_warn_restart_required(self):
        if self._restart_required:
            self._restart_required = False
            wx.MessageBox(
                self.main_window.i18n.t("restart_required_message"),
                self.main_window.i18n.t("settings_title"),
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
