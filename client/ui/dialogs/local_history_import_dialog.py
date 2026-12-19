"""Accessible dialog for importing local WhatsApp conversation backups."""

from __future__ import annotations

import logging
import threading

import wx

from app_paths import data_path
from core.checklist_control import ChecklistCtrl
from core.local_history_import import (
    ALL_MEDIA_KINDS,
    ALL_SOURCES,
    ImportRequest,
    LocalImportError,
    MEDIA_KIND_AUDIO,
    MEDIA_KIND_DOCUMENT,
    MEDIA_KIND_IMAGE,
    MEDIA_KIND_STICKER,
    MEDIA_KIND_VIDEO,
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
from core.local_history_import.ui_helpers import (
    build_import_request,
    chat_choices_from_window,
    error_message_key,
    format_backup_label,
    format_ios_backup_label,
    format_preview_summary,
    format_size_mb,
    secret_label_key,
    should_show_secret_field,
    source_hint_key,
)
from core.type_ahead_controls import TypeAheadChoice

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
        self._preview_busy = False
        self._last_preview = None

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
        sizer.Add(self._media_kinds_list, 0, wx.EXPAND | wx.ALL, 8)

        self._preview_btn = wx.Button(self, label=i18n.t("local_import_preview_button"))
        self._preview_btn.Bind(wx.EVT_BUTTON, self._on_preview)
        sizer.Add(self._preview_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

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
        actions.Add(self._start_btn, 0, wx.RIGHT, 8)
        actions.Add(self._close_btn, 0)
        sizer.Add(actions, 0, wx.ALL | wx.ALIGN_RIGHT, 8)

        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.SetSizer(sizer)
        self.SetMinSize((580, -1))

        # Reading the backup folders can be slow; fill the lists off the UI thread.
        self._apply_detected_backups([])
        self._apply_safety_backups([])
        self._start_scan()
        self._sync_source_fields()
        self._sync_media_kinds_fields()
        self.CentreOnParent()
        self._source_radio.SetFocus()

    def _on_char_hook(self, event) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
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

    def _sync_media_kinds_fields(self) -> None:
        self._last_preview = None
        show_kinds = bool(self._include_media_check.GetValue())
        self._set_visible((self._media_kinds_label, self._media_kinds_list), show_kinds)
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
        self.Layout()
        self.Fit()

    def _on_source_changed(self, event=None) -> None:
        self._last_preview = None
        self._path_ctrl.SetValue("")
        self._secret_ctrl.SetValue("")
        if self._selected_source() == SOURCE_IOS_BACKUP and self._discovered_backups:
            self._path_ctrl.SetValue(self._discovered_backups[0].path)
        self._summary_ctrl.SetValue("")
        self._sync_source_fields()

    def _on_detected_selected(self, event=None) -> None:
        self._last_preview = None
        idx = self._detected_choice.GetSelection()
        if 0 <= idx < len(self._discovered_backups):
            self._path_ctrl.SetValue(self._discovered_backups[idx].path)
            self._sync_secret_visibility()

    def _on_path_changed(self, event=None) -> None:
        self._last_preview = None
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
                self._last_preview = None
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
                self._last_preview = None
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
        return build_import_request(
            kind,
            path,
            secret,
            self._media_path_ctrl.GetValue(),
            chat_choice,
            include_media,
            self._media_kinds_list.get_checked() if include_media else (),
            self._own_name_ctrl.GetValue(),
        )

    def _on_preview(self, event=None) -> None:
        if self._preview_busy:
            return
        i18n = self._mw.i18n
        req, err_key = self._build_request()
        if err_key:
            wx.MessageBox(i18n.t(err_key), self._mw.app_name, wx.OK | wx.ICON_WARNING, self)
            return
        assert req is not None
        self._preview_busy = True
        self._preview_btn.Enable(False)
        self._summary_ctrl.SetValue(i18n.t("local_import_preview_working"))
        self._mw.speak_output.output(i18n.t("local_import_preview_working"))

        existing = set(getattr(self._mw, "chats", {}).keys())
        lids = dict(getattr(self._mw, "_lid_to_phone", {}))
        try:
            own = data_path()
        except RuntimeError:
            own = ""

        def work() -> None:
            try:
                prev = preview_import(req, existing_chats=existing, lid_to_phone=lids, own_dir=own)
                text = format_preview_summary(prev, i18n.t)
                wx.CallAfter(self._finish_preview, text, True, req=req, preview=prev)
            except LocalImportError as err:
                wx.CallAfter(self._finish_preview, i18n.t(error_message_key(err.code)), False)
            except Exception:
                logging.exception("[local-import] preview failed")
                wx.CallAfter(self._finish_preview, i18n.t("local_import_err_generic"), False)

        threading.Thread(target=work, daemon=True, name="local-import-preview").start()

    def _finish_preview(self, text: str, ok: bool, req=None, preview=None) -> None:
        self._preview_busy = False
        self._last_preview = (req, preview) if (ok and req is not None and preview is not None) else None
        try:
            self._preview_btn.Enable(True)
            self._summary_ctrl.SetValue(text)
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
        self.EndModal(wx.ID_OK)
        if restart == wx.YES:
            self._mw.real_exit()

    def _on_start_import(self, event=None) -> None:
        i18n = self._mw.i18n
        req, err_key = self._build_request()
        if err_key:
            wx.MessageBox(i18n.t(err_key), self._mw.app_name, wx.OK | wx.ICON_WARNING, self)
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
        self.EndModal(wx.ID_OK)
        if restart == wx.YES:
            self._mw.real_exit()
