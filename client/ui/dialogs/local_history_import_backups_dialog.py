"""Accessible modal dialog for managing local import safety backups."""

from __future__ import annotations

import logging
import threading

import wx

from app_paths import data_path
from core.local_history_import import (
    LocalImportError,
    delete_safety_backup,
    list_safety_backups,
    request_pending_undo,
)
from core.local_history_import.ui_helpers import (
    error_message_key,
    format_backup_label,
    format_size_mb,
)
from core.type_ahead_controls import TypeAheadChoice


class LocalImportSafetyBackupsDialog(wx.Dialog):
    """Manage pre-import safety backups (restore/undo or delete)."""

    def __init__(self, parent, main_window, safety_backups=()):
        self._mw = main_window
        self._safety_backups = list(safety_backups or ())
        self._scan_cancel_event = threading.Event()
        self.undo_queued = False
        self.restart_requested = False
        i18n = main_window.i18n

        super().__init__(
            parent,
            title=i18n.t("local_import_backups_title"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )

        sizer = wx.BoxSizer(wx.VERTICAL)

        self._backups_label = wx.StaticText(
            self, label=i18n.t("local_import_backups_label")
        )
        sizer.Add(self._backups_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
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
        self._close_btn = wx.Button(self, wx.ID_CANCEL, i18n.t("close"))
        self._close_btn.Bind(wx.EVT_BUTTON, self._on_close)
        actions.Add(self._close_btn, 0)
        sizer.Add(actions, 0, wx.ALL | wx.ALIGN_RIGHT, 8)

        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.SetSizer(sizer)
        self.SetMinSize((460, -1))
        self._apply_safety_backups(self._safety_backups)
        self.Layout()
        self.Fit()
        self.CentreOnParent()
        if self._safety_backups:
            self._backups_choice.SetFocus()
        else:
            self._close_btn.SetFocus()
        self._start_refresh()

    def get_safety_backups(self) -> list:
        return list(self._safety_backups)

    def _on_close(self, event=None) -> None:
        self._scan_cancel_event.set()
        self.EndModal(wx.ID_CANCEL)

    def _on_char_hook(self, event) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self._on_close()
            return
        event.Skip()

    def _apply_safety_backups(self, backups) -> None:
        i18n = self._mw.i18n
        self._safety_backups = list(backups or ())
        self._backups_choice.Clear()
        if not self._safety_backups:
            self._backups_choice.Append(i18n.t("local_import_no_safety_backups"))
            self._backups_choice.SetSelection(0)
            focused = wx.Window.FindFocus()
            if focused in (
                self._backups_choice,
                self._undo_btn,
                self._delete_backup_btn,
            ):
                self._close_btn.SetFocus()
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

    def _start_refresh(self) -> None:
        try:
            own = data_path()
        except RuntimeError:
            own = ""
        if not own:
            return
        cancel_ev = self._scan_cancel_event

        def work() -> None:
            try:
                safety = list_safety_backups(own)
            except Exception:
                logging.exception("[local-import] could not list safety backups")
                return
            if not cancel_ev.is_set():
                wx.CallAfter(self._finish_refresh, safety)

        threading.Thread(
            target=work, daemon=True, name="local-import-backups-scan"
        ).start()

    def _finish_refresh(self, safety) -> None:
        if self._scan_cancel_event.is_set():
            return
        try:
            self._apply_safety_backups(safety)
        except RuntimeError:
            return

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
            i18n.t("local_import_delete_backup_confirm").format(
                size=format_size_mb(item.size_bytes)
            ),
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
                i18n.t(error_message_key(err.code)),
                self._mw.app_name,
                wx.OK | wx.ICON_ERROR,
                self,
            )
            return
        remaining = [b for b in self._safety_backups if b.filename != item.filename]
        self._apply_safety_backups(remaining)
        msg = i18n.t("local_import_delete_backup_done").format(
            size=format_size_mb(freed)
        )
        self._start_refresh()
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
                i18n.t(error_message_key(err.code)),
                self._mw.app_name,
                wx.OK | wx.ICON_ERROR,
                self,
            )
            return
        restart = wx.MessageBox(
            i18n.t("local_import_restart_now"),
            self._mw.app_name,
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        self.undo_queued = True
        self.restart_requested = restart == wx.YES
        self._scan_cancel_event.set()
        self.EndModal(wx.ID_OK)
