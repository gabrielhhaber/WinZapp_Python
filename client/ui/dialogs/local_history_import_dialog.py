"""Accessible dialog for importing local WhatsApp conversation backups."""

from __future__ import annotations

import logging
import threading
import time

import wx

from app_paths import data_path
from core.checklist_control import ChecklistCtrl
from core.local_history_import import (
    ALL_CHAT_SCOPES,
    ALL_MEDIA_DIRECTIONS,
    ALL_MEDIA_KINDS,
    ALL_PERIOD_PRESETS,
    ALL_SOURCES,
    CHAT_SCOPE_ALL,
    CHAT_SCOPE_SELECTED,
    ImportRequest,
    LocalImportError,
    MEDIA_DIRECTION_ALL,
    MEDIA_KIND_AUDIO,
    MEDIA_KIND_DOCUMENT,
    MEDIA_KIND_IMAGE,
    MEDIA_KIND_STICKER,
    MEDIA_KIND_VIDEO,
    PERIOD_ALL,
    PERIOD_CUSTOM,
    SOURCE_ANDROID_BACKUP,
    SOURCE_EXPORT_TXT,
    SOURCE_IOS_BACKUP,
    SOURCE_IOS_FOLDER,
    delete_safety_backup,
    discover_ios_backups,
    list_safety_backups,
    preview_import,
    request_pending_import,
    request_pending_undo,
)
from core.local_history_import.filters import date_format_example
from core.local_history_import.ios_backup_crypto import clear_ios_extracted_db_cache
from core.local_history_import.ui_helpers import (
    build_import_request,
    chat_choices_from_window,
    error_message_key,
    format_backup_label,
    format_import_error,
    format_ios_backup_label,
    format_pick_chats_button_label,
    format_preview_summary,
    format_size_mb,
    format_validation_error,
    secret_label_key,
    should_show_secret_field,
    source_hint_key,
    validate_source_for_chat_list,
)
from core.type_ahead_controls import TypeAheadChoice
from ui.dialogs.local_history_import_chats_dialog import LocalImportChatsDialog

_SOURCE_LABEL_KEYS = (
    "local_import_source_ios_backup",
    "local_import_source_ios_folder",
    "local_import_source_android",
    "local_import_source_txt",
)

_MEDIA_KIND_ROWS = (
    (MEDIA_KIND_IMAGE, "local_import_media_kind_image"),
    (MEDIA_KIND_VIDEO, "local_import_media_kind_video"),
    (MEDIA_KIND_AUDIO, "local_import_media_kind_audio"),
    (MEDIA_KIND_DOCUMENT, "local_import_media_kind_document"),
    (MEDIA_KIND_STICKER, "local_import_media_kind_sticker"),
)

_MEDIA_DIRECTION_LABEL_KEYS = (
    "local_import_media_direction_all",
    "local_import_media_direction_received",
    "local_import_media_direction_sent",
)

_PERIOD_LABEL_KEYS = (
    "local_import_period_all",
    "local_import_period_last_month",
    "local_import_period_last_6_months",
    "local_import_period_last_year",
    "local_import_period_custom",
)

_CHAT_SCOPE_LABEL_KEYS = (
    "local_import_chat_scope_all",
    "local_import_chat_scope_private",
    "local_import_chat_scope_groups",
    "local_import_chat_scope_selected",
)


class LocalHistoryImportDialog(wx.Dialog):
    """Settings > Advanced dialog for local history import and safety backups."""

    def __init__(self, parent, main_window):
        self._mw = main_window
        i18n = main_window.i18n
        super().__init__(
            parent,
            title=i18n.t("local_import_title"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self._discovered_backups = []
        self._safety_backups = []
        self._chat_choices = chat_choices_from_window(main_window)
        self._selected_chat_jids: set[str] = set()
        self._selected_chat_aliases: dict[str, tuple[str, ...]] = {}
        self._cached_source_chats = None
        self._preview_busy = False
        self._preview_seq = 0
        self._preview_cancel_event = threading.Event()
        self._scan_cancel_event = threading.Event()
        self._last_preview = None
        self._last_preview_pct = -1

        sizer = wx.BoxSizer(wx.VERTICAL)

        self._source_radio = wx.RadioBox(
            self,
            label=i18n.t("local_import_source_label"),
            choices=[i18n.t(key) for key in _SOURCE_LABEL_KEYS],
            majorDimension=1,
            style=wx.RA_SPECIFY_COLS,
        )
        self._source_radio.SetSelection(0)
        self._source_radio.Bind(wx.EVT_RADIOBOX, self._on_source_changed)
        sizer.Add(self._source_radio, 0, wx.EXPAND | wx.ALL, 8)

        # Note (not followed immediately by a field, so treated as explanatory text)
        self._hint_label = wx.StaticText(self, label=i18n.t("local_import_hint_ios_backup"))
        sizer.Add(self._hint_label, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._detected_label = wx.StaticText(
            self, label=i18n.t("local_import_detected_backups_label")
        )
        sizer.Add(self._detected_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._detected_choice = TypeAheadChoice(self, choices=[])
        self._detected_choice.Bind(wx.EVT_CHOICE, self._on_detected_selected)
        sizer.Add(self._detected_choice, 0, wx.EXPAND | wx.ALL, 8)

        self._path_label = wx.StaticText(self, label=i18n.t("local_import_path_label"))
        sizer.Add(self._path_label, 0, wx.LEFT | wx.RIGHT, 8)
        path_row = wx.BoxSizer(wx.HORIZONTAL)
        self._path_ctrl = wx.TextCtrl(self, style=wx.TE_DONTWRAP)
        self._path_ctrl.Bind(wx.EVT_TEXT, self._on_path_changed)
        self._browse_btn = wx.Button(self, label=i18n.t("local_import_browse_button"))
        self._browse_btn.Bind(wx.EVT_BUTTON, self._on_browse_source)
        path_row.Add(self._path_ctrl, 1, wx.EXPAND | wx.RIGHT, 6)
        path_row.Add(self._browse_btn, 0)
        sizer.Add(path_row, 0, wx.EXPAND | wx.ALL, 8)

        self._media_path_label = wx.StaticText(
            self, label=i18n.t("local_import_media_path_label")
        )
        sizer.Add(self._media_path_label, 0, wx.LEFT | wx.RIGHT, 8)
        media_row = wx.BoxSizer(wx.HORIZONTAL)
        self._media_path_ctrl = wx.TextCtrl(self, style=wx.TE_DONTWRAP)
        self._browse_media_btn = wx.Button(
            self, label=i18n.t("local_import_browse_media_button")
        )
        self._browse_media_btn.Bind(wx.EVT_BUTTON, self._on_browse_media)
        media_row.Add(self._media_path_ctrl, 1, wx.EXPAND | wx.RIGHT, 6)
        media_row.Add(self._browse_media_btn, 0)
        sizer.Add(media_row, 0, wx.EXPAND | wx.ALL, 8)

        self._secret_label = wx.StaticText(
            self, label=i18n.t("local_import_ios_password_label")
        )
        sizer.Add(self._secret_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._secret_ctrl = wx.TextCtrl(self, style=wx.TE_PASSWORD | wx.TE_DONTWRAP)
        sizer.Add(self._secret_ctrl, 0, wx.EXPAND | wx.ALL, 8)

        self._target_chat_label = wx.StaticText(
            self, label=i18n.t("local_import_target_chat_label")
        )
        sizer.Add(self._target_chat_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._target_chat_choice = TypeAheadChoice(
            self, choices=[label for _jid, label in self._chat_choices]
        )
        sizer.Add(self._target_chat_choice, 0, wx.EXPAND | wx.ALL, 8)

        self._own_name_label = wx.StaticText(self, label=i18n.t("local_import_own_name_label"))
        sizer.Add(self._own_name_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._own_name_ctrl = wx.TextCtrl(self, style=wx.TE_DONTWRAP)
        sizer.Add(self._own_name_ctrl, 0, wx.EXPAND | wx.ALL, 8)

        self._include_media_check = wx.CheckBox(
            self, label=i18n.t("local_import_include_media_check")
        )
        self._include_media_check.SetValue(True)
        self._include_media_check.Bind(wx.EVT_CHECKBOX, lambda e: self._sync_media_kinds_fields())
        sizer.Add(self._include_media_check, 0, wx.ALL, 8)

        self._media_kinds_label = wx.StaticText(
            self, label=i18n.t("local_import_media_kinds_label")
        )
        sizer.Add(self._media_kinds_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._media_kinds_list = ChecklistCtrl(
            self,
            rows=[(kind, i18n.t(key).replace("&", "")) for kind, key in _MEDIA_KIND_ROWS],
            size=(-1, 125),
        )
        self._media_kinds_list.set_checked(ALL_MEDIA_KINDS)
        self._media_kinds_list.on_changed(self._on_media_kinds_changed)
        sizer.Add(self._media_kinds_list, 0, wx.EXPAND | wx.ALL, 8)

        self._media_direction_label = wx.StaticText(
            self, label=i18n.t("local_import_media_direction_label")
        )
        sizer.Add(self._media_direction_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._media_direction_choice = TypeAheadChoice(
            self, choices=[i18n.t(key) for key in _MEDIA_DIRECTION_LABEL_KEYS]
        )
        self._media_direction_choice.SetSelection(0)
        self._media_direction_choice.Bind(wx.EVT_CHOICE, self._invalidate_preview)
        sizer.Add(self._media_direction_choice, 0, wx.EXPAND | wx.ALL, 8)

        # Unified period filter (applies to both messages and media)
        self._period_label = wx.StaticText(
            self, label=i18n.t("local_import_period_label")
        )
        sizer.Add(self._period_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._period_choice = TypeAheadChoice(
            self, choices=[i18n.t(key) for key in _PERIOD_LABEL_KEYS]
        )
        self._period_choice.SetSelection(0)
        self._period_choice.Bind(wx.EVT_CHOICE, self._on_filter_changed)
        sizer.Add(self._period_choice, 0, wx.EXPAND | wx.ALL, 8)

        date_example = date_format_example(i18n.t)
        dates_row = wx.BoxSizer(wx.HORIZONTAL)
        from_col = wx.BoxSizer(wx.VERTICAL)
        self._date_from_label = wx.StaticText(
            self, label=i18n.t("local_import_date_from_label").format(example=date_example)
        )
        self._date_from_ctrl = wx.TextCtrl(self, style=wx.TE_DONTWRAP)
        self._date_from_ctrl.Bind(wx.EVT_TEXT, self._invalidate_preview)
        from_col.Add(self._date_from_label, 0, wx.BOTTOM, 4)
        from_col.Add(self._date_from_ctrl, 0, wx.EXPAND)
        to_col = wx.BoxSizer(wx.VERTICAL)
        self._date_to_label = wx.StaticText(
            self, label=i18n.t("local_import_date_to_label").format(example=date_example)
        )
        self._date_to_ctrl = wx.TextCtrl(self, style=wx.TE_DONTWRAP)
        self._date_to_ctrl.Bind(wx.EVT_TEXT, self._invalidate_preview)
        to_col.Add(self._date_to_label, 0, wx.BOTTOM, 4)
        to_col.Add(self._date_to_ctrl, 0, wx.EXPAND)
        dates_row.Add(from_col, 1, wx.EXPAND | wx.RIGHT, 8)
        dates_row.Add(to_col, 1, wx.EXPAND)
        sizer.Add(dates_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        # Unified conversation filter (hidden for single-chat TXT/ZIP exports)
        self._chat_scope_label = wx.StaticText(
            self, label=i18n.t("local_import_chat_scope_label")
        )
        sizer.Add(self._chat_scope_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._chat_scope_choice = TypeAheadChoice(
            self, choices=[i18n.t(key) for key in _CHAT_SCOPE_LABEL_KEYS]
        )
        self._chat_scope_choice.SetSelection(0)
        self._chat_scope_choice.Bind(wx.EVT_CHOICE, self._on_filter_changed)
        sizer.Add(self._chat_scope_choice, 0, wx.EXPAND | wx.ALL, 8)

        self._pick_chats_btn = wx.Button(
            self, label=i18n.t("local_import_pick_chats_button_none")
        )
        self._pick_chats_btn.Bind(wx.EVT_BUTTON, self._on_pick_chats)
        sizer.Add(self._pick_chats_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._preview_btn = wx.Button(self, label=i18n.t("local_import_preview_button"))
        self._preview_btn.Bind(wx.EVT_BUTTON, self._on_preview)
        sizer.Add(self._preview_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._preview_gauge = wx.Gauge(
            self, range=100, style=wx.GA_HORIZONTAL | wx.GA_SMOOTH
        )
        self._preview_gauge.SetName(i18n.t("local_import_preview_gauge_name"))
        self._preview_gauge.Hide()
        sizer.Add(self._preview_gauge, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._summary_label = wx.StaticText(self, label=i18n.t("local_import_summary_label"))
        sizer.Add(self._summary_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._summary_ctrl = wx.TextCtrl(
            self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_BESTWRAP, size=(-1, 78)
        )
        sizer.Add(self._summary_ctrl, 0, wx.EXPAND | wx.ALL, 8)

        self._backups_label = wx.StaticText(self, label=i18n.t("local_import_backups_label"))
        sizer.Add(self._backups_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._backups_choice = TypeAheadChoice(self, choices=[])
        sizer.Add(self._backups_choice, 0, wx.EXPAND | wx.ALL, 8)

        backup_btns = wx.BoxSizer(wx.HORIZONTAL)
        self._undo_btn = wx.Button(self, label=i18n.t("local_import_undo_button"))
        self._delete_backup_btn = wx.Button(
            self, label=i18n.t("local_import_delete_backup_button")
        )
        self._undo_btn.Bind(wx.EVT_BUTTON, self._on_undo_import)
        self._delete_backup_btn.Bind(wx.EVT_BUTTON, self._on_delete_backup)
        backup_btns.Add(self._undo_btn, 0, wx.RIGHT, 8)
        backup_btns.Add(self._delete_backup_btn, 0)
        sizer.Add(backup_btns, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        actions = wx.BoxSizer(wx.HORIZONTAL)
        self._start_btn = wx.Button(self, label=i18n.t("local_import_start_button"))
        self._start_btn.SetDefault()
        self._start_btn.Bind(wx.EVT_BUTTON, self._on_start_import)
        self._close_btn = wx.Button(self, wx.ID_CANCEL, i18n.t("close"))
        self._close_btn.Bind(wx.EVT_BUTTON, self._on_close)
        actions.Add(self._start_btn, 0, wx.RIGHT, 8)
        actions.Add(self._close_btn, 0)
        sizer.Add(actions, 0, wx.ALL | wx.ALIGN_RIGHT, 8)

        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.SetSizer(sizer)
        self.SetMinSize((580, -1))

        # Reading the backup folders can be slow; fill the lists off the UI thread.
        self._apply_detected_backups([])
        self._apply_safety_backups([])
        self._start_scan()
        self._sync_source_fields()
        self._sync_media_kinds_fields()
        self._sync_filter_fields(relayout=False)
        self.Layout()
        self.Fit()
        self.CentreOnParent()
        self._source_radio.SetFocus()

    def _cleanup_and_end_modal(self, code: int) -> None:
        scan_ev = getattr(self, "_scan_cancel_event", None)
        if scan_ev is not None:
            scan_ev.set()
        preview_ev = getattr(self, "_preview_cancel_event", None)
        if preview_ev is not None:
            preview_ev.set()
        self._preview_busy = False
        clear_ios_extracted_db_cache()
        self.EndModal(code)

    def _on_close(self, event=None) -> None:
        LocalHistoryImportDialog._cleanup_and_end_modal(self, wx.ID_CANCEL)

    def _on_char_hook(self, event) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self._on_close()
            return
        event.Skip()

    def _selected_source(self) -> str:
        idx = self._source_radio.GetSelection()
        if 0 <= idx < len(ALL_SOURCES):
            return ALL_SOURCES[idx]
        return ALL_SOURCES[0]

    def _start_scan(self, detected: bool = True) -> None:
        """List iOS backups and safety backups in a worker, then apply on the UI thread."""
        try:
            own = data_path()
        except RuntimeError:
            own = ""

        def work() -> None:
            try:
                found = discover_ios_backups() if detected else None
            except Exception:
                logging.exception("[local-import] could not list iOS backups")
                found = [] if detected else None
            try:
                safety = list_safety_backups(own) if own else []
            except Exception:
                logging.exception("[local-import] could not list safety backups")
                safety = []
            wx.CallAfter(self._finish_scan, found, safety)

        threading.Thread(target=work, daemon=True, name="local-import-scan").start()

    def _finish_scan(self, found, safety) -> None:
        scan_ev = getattr(self, "_scan_cancel_event", None)
        if scan_ev is not None and scan_ev.is_set():
            return
        try:
            if found is not None:
                self._apply_detected_backups(found)
            self._apply_safety_backups(safety)
            self._sync_source_fields()
        except RuntimeError:
            return  # dialog closed while scanning

    def _apply_detected_backups(self, discovered) -> None:
        i18n = self._mw.i18n
        self._discovered_backups = discovered
        self._detected_choice.Clear()
        if not self._discovered_backups:
            self._detected_choice.Append(i18n.t("local_import_no_ios_backups"))
            self._detected_choice.SetSelection(0)
            return
        for item in self._discovered_backups:
            self._detected_choice.Append(format_ios_backup_label(item, i18n.t))
        self._detected_choice.SetSelection(0)
        if not self._path_ctrl.GetValue().strip():
            self._path_ctrl.SetValue(self._discovered_backups[0].path)

    def _apply_safety_backups(self, backups) -> None:
        i18n = self._mw.i18n
        self._safety_backups = backups
        self._backups_choice.Clear()
        if not self._safety_backups:
            self._backups_choice.Append(i18n.t("local_import_no_safety_backups"))
            self._backups_choice.SetSelection(0)
            self._backups_choice.Enable(False)
            self._undo_btn.Enable(False)
            self._delete_backup_btn.Enable(False)
            return
        for item in self._safety_backups:
            self._backups_choice.Append(format_backup_label(item, i18n.t))
        self._backups_choice.SetSelection(0)
        self._backups_choice.Enable(True)
        self._undo_btn.Enable(True)
        self._delete_backup_btn.Enable(True)

    @staticmethod
    def _set_visible(controls, visible: bool, enable: bool | None = None) -> None:
        enabled = visible if enable is None else enable
        for ctrl in controls:
            ctrl.Show(visible)
            ctrl.Enable(enabled)

    def _sync_secret_visibility(self, relayout: bool = True) -> None:
        i18n = self._mw.i18n
        kind = self._selected_source()
        label_key = secret_label_key(kind)
        self._secret_label.SetLabel(
            i18n.t("local_import_android_key_label")
            if label_key == "local_import_android_key_label"
            else i18n.t("local_import_ios_password_label")
        )
        show_secret = should_show_secret_field(
            kind, self._path_ctrl.GetValue(), self._discovered_backups
        )
        self._set_visible((self._secret_label, self._secret_ctrl), show_secret)
        if not show_secret:
            self._secret_ctrl.SetValue("")
        if relayout:
            self.Layout()
            self.Fit()

    def _clear_stale_summary(self) -> None:
        self._last_preview = None
        self._preview_seq = getattr(self, "_preview_seq", 0) + 1
        if self._preview_busy:
            self._preview_busy = False
            cancel_ev = getattr(self, "_preview_cancel_event", None)
            if cancel_ev is not None:
                cancel_ev.set()
            try:
                gauge = getattr(self, "_preview_gauge", None)
                if gauge is not None:
                    gauge.Show(False)
                btn = getattr(self, "_preview_btn", None)
                if btn is not None:
                    btn.Enable(True)
                self._summary_ctrl.SetValue("")
                if hasattr(self, "Layout"):
                    self.Layout()
                if hasattr(self, "Fit"):
                    self.Fit()
            except RuntimeError:
                return
            return
        self._summary_ctrl.SetValue("")

    def _sync_media_direction_enabled(self) -> None:
        show_kinds = bool(self._include_media_check.GetValue())
        has_kinds = show_kinds and bool(
            self._media_kinds_list.get_checked()
            if hasattr(self._media_kinds_list, "get_checked")
            else True
        )
        for attr in ("_media_direction_label", "_media_direction_choice"):
            ctrl = getattr(self, attr, None)
            if ctrl is not None:
                if not has_kinds and wx.Window.FindFocus() is ctrl:
                    self._media_kinds_list.SetFocus()
                ctrl.Enable(has_kinds)

    def _on_media_kinds_changed(self, event=None) -> None:
        self._clear_stale_summary()
        self._sync_media_direction_enabled()

    def _sync_media_kinds_fields(self) -> None:
        self._clear_stale_summary()
        show_kinds = bool(self._include_media_check.GetValue())
        ctrls = [self._media_kinds_label, self._media_kinds_list]
        for attr in ("_media_direction_label", "_media_direction_choice"):
            ctrl = getattr(self, attr, None)
            if ctrl is not None:
                ctrls.append(ctrl)
        self._set_visible(tuple(ctrls), show_kinds)
        if show_kinds:
            LocalHistoryImportDialog._sync_media_direction_enabled(self)
        self.Layout()
        self.Fit()

    def _sync_source_fields(self) -> None:
        i18n = self._mw.i18n
        kind = self._selected_source()
        self._hint_label.SetLabel(i18n.t(source_hint_key(kind)))
        self._hint_label.Wrap(540)

        is_ios_backup = kind == SOURCE_IOS_BACKUP
        is_android = kind == SOURCE_ANDROID_BACKUP
        is_txt = kind == SOURCE_EXPORT_TXT

        self._set_visible(
            (self._detected_label,), is_ios_backup
        )
        self._set_visible(
            (self._detected_choice,),
            is_ios_backup,
            enable=is_ios_backup and bool(self._discovered_backups),
        )
        self._set_visible(
            (self._media_path_label, self._media_path_ctrl, self._browse_media_btn),
            is_android,
        )
        self._set_visible((self._target_chat_label,), is_txt)
        self._set_visible(
            (self._target_chat_choice,),
            is_txt,
            enable=is_txt and bool(self._chat_choices),
        )
        self._set_visible((self._own_name_label, self._own_name_ctrl), is_txt)
        self._sync_secret_visibility(relayout=False)
        self._sync_filter_fields(relayout=False)
        self.Layout()
        self.Fit()

    def _selected_period(self) -> str:
        idx = self._period_choice.GetSelection()
        if 0 <= idx < len(ALL_PERIOD_PRESETS):
            return ALL_PERIOD_PRESETS[idx]
        return PERIOD_ALL

    def _selected_chat_scope(self) -> str:
        idx = self._chat_scope_choice.GetSelection()
        if 0 <= idx < len(ALL_CHAT_SCOPES):
            return ALL_CHAT_SCOPES[idx]
        return CHAT_SCOPE_ALL

    def _selected_media_direction(self) -> str:
        choice = getattr(self, "_media_direction_choice", None)
        if choice is None:
            return MEDIA_DIRECTION_ALL
        idx = choice.GetSelection()
        if 0 <= idx < len(ALL_MEDIA_DIRECTIONS):
            return ALL_MEDIA_DIRECTIONS[idx]
        return MEDIA_DIRECTION_ALL

    def _update_pick_chats_button(self) -> None:
        label = format_pick_chats_button_label(len(self._selected_chat_jids), self._mw.i18n.t)
        self._pick_chats_btn.SetLabel(label)

    def _sync_filter_fields(self, relayout: bool = True) -> None:
        is_custom = self._selected_period() == PERIOD_CUSTOM
        self._set_visible(
            (
                self._date_from_label,
                self._date_from_ctrl,
                self._date_to_label,
                self._date_to_ctrl,
            ),
            is_custom,
        )
        is_txt = self._selected_source() == SOURCE_EXPORT_TXT
        self._set_visible((self._chat_scope_label, self._chat_scope_choice), not is_txt)
        show_pick = (not is_txt) and self._selected_chat_scope() == CHAT_SCOPE_SELECTED
        self._update_pick_chats_button()
        self._set_visible((self._pick_chats_btn,), show_pick)
        if relayout:
            self.Layout()
            self.Fit()

    def _invalidate_preview(self, event=None) -> None:
        self._clear_stale_summary()
        if event is not None:
            event.Skip()

    def _clear_chat_selection(self) -> None:
        self._selected_chat_jids.clear()
        self._selected_chat_aliases.clear()
        self._cached_source_chats = None
        self._update_pick_chats_button()

    def _on_filter_changed(self, event=None) -> None:
        self._clear_stale_summary()
        self._sync_filter_fields()

    def _focus_validation_error(self, err_key: str) -> None:
        target = None
        if err_key == "local_import_err_no_chats_selected":
            target = self._pick_chats_btn
        elif err_key in ("local_import_err_custom_dates_required", "local_import_err_date_range_inverted"):
            target = self._date_from_ctrl
        elif err_key == "local_import_err_invalid_date":
            from core.local_history_import.filters import parse_local_date

            start_txt = self._date_from_ctrl.GetValue().strip()
            if start_txt and parse_local_date(start_txt, t=self._mw.i18n.t) is None:
                target = self._date_from_ctrl
            else:
                target = self._date_to_ctrl
        elif err_key in ("local_import_err_key_required", "local_import_err_password_required"):
            target = self._secret_ctrl
        elif err_key == "local_import_err_source_not_found":
            target = self._path_ctrl
        elif err_key == "local_import_err_target_chat_required":
            target = self._target_chat_choice
        if target is not None and target.IsShown() and target.IsEnabled():
            target.SetFocus()

    def _on_pick_chats(self, event=None) -> None:
        i18n = self._mw.i18n
        kind = self._selected_source()
        path = self._path_ctrl.GetValue().strip()
        secret = (
            self._secret_ctrl.GetValue().strip()
            if should_show_secret_field(kind, path, self._discovered_backups)
            else ""
        )
        err_key = validate_source_for_chat_list(kind, path, secret)
        if err_key:
            wx.MessageBox(
                format_validation_error(err_key, i18n.t),
                self._mw.app_name,
                wx.OK | wx.ICON_WARNING,
                self,
            )
            self._focus_validation_error(err_key)
            return

        cache_key = (kind, path, secret)
        cached = (
            self._cached_source_chats[1]
            if self._cached_source_chats is not None and self._cached_source_chats[0] == cache_key
            else None
        )
        source_req = ImportRequest(
            source_kind=kind,
            source_path=path,
            include_media=False,
            media_kinds=(),
            secret=secret,
            media_dir=self._media_path_ctrl.GetValue().strip(),
        )
        dlg = LocalImportChatsDialog(
            self,
            self._mw,
            source_req,
            selected_jids=self._selected_chat_jids,
            cached_chats=cached,
            existing_chat_names=dict(self._chat_choices),
        )
        try:
            loaded = None
            if dlg.ShowModal() == wx.ID_OK:
                self._selected_chat_jids = set(dlg.get_selected_jids())
                self._selected_chat_aliases = dlg.get_selected_alias_map()
                self._clear_stale_summary()
                self._update_pick_chats_button()
                self._mw.speak_output.output(self._pick_chats_btn.GetLabel().replace("&", ""))
            loaded = dlg.get_loaded_chats()
            if loaded is not None:
                self._cached_source_chats = (cache_key, loaded)
        finally:
            dlg.Destroy()
        if self._pick_chats_btn.IsShown():
            self._pick_chats_btn.SetFocus()

    def _on_source_changed(self, event=None) -> None:
        self._last_preview = None
        self._clear_chat_selection()
        self._path_ctrl.SetValue("")
        self._secret_ctrl.SetValue("")
        if self._selected_source() == SOURCE_IOS_BACKUP and self._discovered_backups:
            self._path_ctrl.SetValue(self._discovered_backups[0].path)
        self._summary_ctrl.SetValue("")
        self._sync_source_fields()

    def _on_detected_selected(self, event=None) -> None:
        self._clear_stale_summary()
        self._clear_chat_selection()
        idx = self._detected_choice.GetSelection()
        if 0 <= idx < len(self._discovered_backups):
            self._path_ctrl.SetValue(self._discovered_backups[idx].path)
            self._sync_secret_visibility()

    def _on_path_changed(self, event=None) -> None:
        self._clear_stale_summary()
        self._clear_chat_selection()
        if self._selected_source() == SOURCE_IOS_BACKUP:
            self._sync_secret_visibility()
        if event is not None:
            event.Skip()

    def _on_browse_source(self, event=None) -> None:
        i18n = self._mw.i18n
        kind = self._selected_source()
        if kind in (SOURCE_IOS_BACKUP, SOURCE_IOS_FOLDER):
            dlg = wx.DirDialog(
                self,
                i18n.t("local_import_pick_folder"),
                style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST,
            )
        elif kind == SOURCE_ANDROID_BACKUP:
            dlg = wx.FileDialog(
                self,
                i18n.t("local_import_pick_file"),
                wildcard="WhatsApp Backup (*.crypt15;*.db)|*.crypt15;*.db",
                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
            )
        else:
            dlg = wx.FileDialog(
                self,
                i18n.t("local_import_pick_file"),
                wildcard="WhatsApp Export (*.txt;*.zip)|*.txt;*.zip",
                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
            )
        try:
            if dlg.ShowModal() == wx.ID_OK:
                self._clear_stale_summary()
                self._clear_chat_selection()
                self._path_ctrl.SetValue(dlg.GetPath())
                self._sync_secret_visibility()
        finally:
            dlg.Destroy()

    def _on_browse_media(self, event=None) -> None:
        i18n = self._mw.i18n
        dlg = wx.DirDialog(
            self,
            i18n.t("local_import_pick_media_folder"),
            style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST,
        )
        try:
            if dlg.ShowModal() == wx.ID_OK:
                self._clear_stale_summary()
                self._media_path_ctrl.SetValue(dlg.GetPath())
        finally:
            dlg.Destroy()

    def _build_request(self) -> tuple[ImportRequest | None, str | None]:
        kind = self._selected_source()
        path = self._path_ctrl.GetValue().strip()
        secret = (
            self._secret_ctrl.GetValue().strip()
            if should_show_secret_field(kind, path, self._discovered_backups)
            else ""
        )
        chat_choice = None
        if kind == SOURCE_EXPORT_TXT:
            idx = self._target_chat_choice.GetSelection()
            if 0 <= idx < len(self._chat_choices):
                chat_choice = tuple(self._chat_choices[idx])
        include_media = bool(self._include_media_check.GetValue())
        period_preset = self._selected_period()
        expanded_selected_jids: list[str] = []
        for jid in sorted(self._selected_chat_jids):
            expanded_selected_jids.append(jid)
            expanded_selected_jids.extend(self._selected_chat_aliases.get(jid, ()))
        return build_import_request(
            kind,
            path,
            secret,
            self._media_path_ctrl.GetValue(),
            chat_choice,
            include_media,
            self._media_kinds_list.get_checked() if include_media else (),
            self._own_name_ctrl.GetValue(),
            period_preset=period_preset,
            date_from_text=self._date_from_ctrl.GetValue() if period_preset == PERIOD_CUSTOM else "",
            date_to_text=self._date_to_ctrl.GetValue() if period_preset == PERIOD_CUSTOM else "",
            chat_scope=self._selected_chat_scope(),
            selected_chat_jids=tuple(dict.fromkeys(a for a in expanded_selected_jids if a)),
            media_direction=(
                self._selected_media_direction() if include_media else MEDIA_DIRECTION_ALL
            ),
            t=self._mw.i18n.t,
        )

    def _on_preview(self, event=None) -> None:
        if self._preview_busy:
            return
        i18n = self._mw.i18n
        req, err_key = self._build_request()
        if err_key:
            wx.MessageBox(
                format_validation_error(err_key, i18n.t),
                self._mw.app_name,
                wx.OK | wx.ICON_WARNING,
                self,
            )
            self._focus_validation_error(err_key)
            return
        assert req is not None
        self._preview_busy = True
        self._preview_seq = getattr(self, "_preview_seq", 0) + 1
        seq = self._preview_seq
        cancel_event = threading.Event()
        self._preview_cancel_event = cancel_event
        self._last_preview_pct = 0
        self._preview_gauge.SetValue(0)
        self._preview_gauge.Show(True)
        self._summary_ctrl.SetValue(i18n.t("local_import_preview_working"))
        focused = wx.Window.FindFocus()
        if focused is None or focused is self._preview_btn:
            self._summary_ctrl.SetFocus()
        self._preview_btn.Enable(False)
        self.Layout()
        self.Fit()
        self._mw.speak_output.output(i18n.t("local_import_preview_working"))

        existing = set(getattr(self._mw, "chats", {}).keys())
        lids = dict(getattr(self._mw, "_lid_to_phone", {}))
        try:
            own = data_path()
        except RuntimeError:
            own = ""

        last_ui_ts = [0.0]
        last_sent_pct = [0]

        def on_preview_progress(percent: int) -> None:
            if cancel_event.is_set():
                return
            pct = max(0, min(100, int(percent)))
            if pct <= last_sent_pct[0]:
                return
            now = time.monotonic()
            if last_ui_ts[0] > 0.0 and pct < 100 and (now - last_ui_ts[0]) < 0.20:
                return
            last_sent_pct[0] = pct
            last_ui_ts[0] = now
            wx.CallAfter(self._update_preview_progress, pct, seq)

        def work() -> None:
            try:
                prev = preview_import(
                    req,
                    existing_chats=existing,
                    lid_to_phone=lids,
                    cancel_check=cancel_event.is_set,
                    own_dir=own,
                    progress_cb=on_preview_progress,
                )
                text = format_preview_summary(prev, i18n.t)
                wx.CallAfter(self._finish_preview, text, True, req=req, preview=prev, seq=seq)
            except LocalImportError as err:
                wx.CallAfter(self._finish_preview, format_import_error(err, i18n.t), False, seq=seq)
            except Exception:
                logging.exception("[local-import] preview failed")
                wx.CallAfter(self._finish_preview, i18n.t("local_import_err_generic"), False, seq=seq)

        threading.Thread(target=work, daemon=True, name="local-import-preview").start()

    def _update_preview_progress(self, percent: int, seq: int | None = None) -> None:
        if seq is not None and seq != getattr(self, "_preview_seq", seq):
            return
        if not self._preview_busy or self._preview_cancel_event.is_set():
            return
        pct = max(0, min(100, int(percent)))
        if pct <= getattr(self, "_last_preview_pct", -1):
            return
        self._last_preview_pct = pct
        try:
            self._preview_gauge.SetValue(pct)
        except RuntimeError:
            return

    def _finish_preview(self, text: str, ok: bool, req=None, preview=None, seq: int | None = None) -> None:
        if seq is not None and seq != getattr(self, "_preview_seq", seq):
            return
        self._preview_busy = False
        if self._preview_cancel_event.is_set():
            return
        self._last_preview = (req, preview) if (ok and req is not None and preview is not None) else None
        try:
            gauge = getattr(self, "_preview_gauge", None)
            if gauge is not None:
                if ok:
                    gauge.SetValue(100)
                gauge.Show(False)
            self._preview_btn.Enable(True)
            self._summary_ctrl.SetValue(text)
            if hasattr(self, "Layout"):
                self.Layout()
            if hasattr(self, "Fit"):
                self.Fit()
        except RuntimeError:
            return
        self._mw.speak_output.output(text)
        if not ok:
            wx.MessageBox(text, self._mw.app_name, wx.OK | wx.ICON_WARNING, self)

    def _selected_safety_backup(self):
        idx = self._backups_choice.GetSelection()
        if 0 <= idx < len(self._safety_backups):
            return self._safety_backups[idx]
        return None

    def _on_delete_backup(self, event=None) -> None:
        i18n = self._mw.i18n
        item = self._selected_safety_backup()
        if item is None:
            return
        answer = wx.MessageBox(
            i18n.t("local_import_delete_backup_confirm").format(size=format_size_mb(item.size_bytes)),
            self._mw.app_name,
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        if answer != wx.YES:
            return
        try:
            freed = delete_safety_backup(data_path(), item.filename)
        except LocalImportError as err:
            wx.MessageBox(
                i18n.t(error_message_key(err.code)), self._mw.app_name, wx.OK | wx.ICON_ERROR, self
            )
            return
        msg = i18n.t("local_import_delete_backup_done").format(size=format_size_mb(freed))
        self._start_scan(detected=False)
        self._mw.speak_output.output(msg)
        wx.MessageBox(msg, self._mw.app_name, wx.OK | wx.ICON_INFORMATION, self)

    def _on_undo_import(self, event=None) -> None:
        i18n = self._mw.i18n
        item = self._selected_safety_backup()
        if item is None:
            return
        answer = wx.MessageBox(
            i18n.t("local_import_undo_confirm"),
            self._mw.app_name,
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        if answer != wx.YES:
            return
        try:
            request_pending_undo(data_path(), item.filename)
        except LocalImportError as err:
            wx.MessageBox(
                i18n.t(error_message_key(err.code)), self._mw.app_name, wx.OK | wx.ICON_ERROR, self
            )
            return
        restart = wx.MessageBox(
            i18n.t("local_import_restart_now"),
            self._mw.app_name,
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        self._cleanup_and_end_modal(wx.ID_OK)
        if restart == wx.YES:
            self._mw.real_exit()

    def _on_start_import(self, event=None) -> None:
        i18n = self._mw.i18n
        req, err_key = self._build_request()
        if err_key:
            wx.MessageBox(
                format_validation_error(err_key, i18n.t),
                self._mw.app_name,
                wx.OK | wx.ICON_WARNING,
                self,
            )
            self._focus_validation_error(err_key)
            return
        assert req is not None
        confirm_msg = i18n.t("local_import_start_confirm")
        if (
            self._last_preview is not None
            and self._last_preview[0] == req
            and self._last_preview[1].available_bytes >= 0
            and self._last_preview[1].estimated_bytes > self._last_preview[1].available_bytes
        ):
            confirm_msg = i18n.t("local_import_preview_low_space") + "\n\n" + confirm_msg
        answer = wx.MessageBox(
            confirm_msg,
            self._mw.app_name,
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        if answer != wx.YES:
            return
        request_pending_import(data_path(), self._mw.key, req)
        restart = wx.MessageBox(
            i18n.t("local_import_restart_now"),
            self._mw.app_name,
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        self._cleanup_and_end_modal(wx.ID_OK)
        if restart == wx.YES:
            self._mw.real_exit()
