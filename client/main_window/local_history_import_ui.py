"""Startup execution of queued local conversation imports and safety-backup undos.

Follows the same startup-before-DatabaseBridge boundary as
``main_window/account_merge_ui.py`` so file-level SQLite changes never race an
open database connection or live WebSocket events.
"""

from __future__ import annotations

import logging
import os
import threading
import time

import wx

from app_paths import data_path
from core.local_history_import import (
    LocalImportError,
    consume_pending_import,
    consume_pending_undo,
    has_pending_import,
    has_pending_undo,
    release_decrypted_caches,
    run_import,
    undo_import_from_backup,
)
from core.local_history_import.filters import has_active_filters
from core.local_history_import.temp_dirs import sweep_leftover_decrypted_dirs_in_background
from core.local_history_import.ui_helpers import (
    error_message_key,
    format_import_error,
    format_import_progress,
)


class _LocalImportProgressDialog(wx.Dialog):
    """Accessible modal progress dialog for startup local history import and undo."""

    def __init__(
        self,
        parent,
        main_window,
        cancel_event: threading.Event | None = None,
        *,
        title: str | None = None,
        starting_text: str | None = None,
        gauge_name: str | None = None,
        cancellable: bool = True,
    ):
        i18n = main_window.i18n
        super().__init__(
            parent,
            title=title or i18n.t("local_import_progress_title"),
            style=wx.DEFAULT_DIALOG_STYLE,
        )
        self._cancel_event = cancel_event or threading.Event()
        self._cancellable = bool(cancellable)
        self._closing = False
        self._last_text = ""
        self._last_percent = -2
        sizer = wx.BoxSizer(wx.VERTICAL)
        self._status = wx.StaticText(
            self, label=starting_text or i18n.t("local_import_progress_starting")
        )
        sizer.Add(self._status, 0, wx.ALL | wx.EXPAND, 12)
        self._gauge = wx.Gauge(self, range=100, style=wx.GA_HORIZONTAL)
        self._gauge.SetName(gauge_name or i18n.t("local_import_progress_gauge_name"))
        sizer.Add(self._gauge, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)
        self._cancel_btn = None
        if self._cancellable:
            self._cancel_btn = wx.Button(self, wx.ID_CANCEL, i18n.t("cancel"))
            self._cancel_btn.Bind(wx.EVT_BUTTON, self._on_cancel)
            sizer.Add(self._cancel_btn, 0, wx.ALL | wx.ALIGN_RIGHT, 12)
        self.Bind(wx.EVT_CLOSE, self._on_cancel)
        self.SetSizerAndFit(sizer)
        self.SetMinSize((420, -1))
        self.CentreOnScreen()

    def _on_cancel(self, event=None) -> None:
        if not getattr(self, "_cancellable", True):
            if event is not None and hasattr(event, "Veto"):
                event.Veto()
            return
        self._cancel_event.set()
        if self._cancel_btn is not None:
            if wx.Window.FindFocus() is self._cancel_btn:
                self.SetFocus()
            self._cancel_btn.Enable(False)

    def update_status(self, text: str, percent: int = -1) -> None:
        if self._closing:
            return
        try:
            if text != self._last_text:
                self._last_text = text
                self._status.SetLabel(text)
            if 0 <= percent <= 100:
                if percent != self._last_percent:
                    self._last_percent = percent
                    self._gauge.SetValue(percent)
            else:
                self._last_percent = -1
                self._gauge.Pulse()
        except RuntimeError:
            return


def merge_may_run_at_startup(own: str) -> bool:
    """Whether this start may merge another copy of the account first.

    True when the user asked for a merge (File menu), or when this account was
    copied from another WinZapp, which may be offered one. The merge only
    brings over messages newer than the newest one both copies hold, so an
    import that ran first could move that point forward and keep the other
    copy's older messages out. Never raises: unsure counts as no.
    """
    try:
        from core import account_merge

        return bool(account_merge.pending_source(own) or account_merge.origin(own)[0])
    except Exception:
        logging.exception("[local-import] could not tell whether a merge is due")
        return False


class LocalHistoryImportMixin:
    """MainWindow mixin handling queued local imports and safety-backup undos."""

    def _run_pending_local_import_early(self) -> None:
        """Run queued local import/undo before API/bridge startup so progress shows immediately.

        No-op (two ``os.path.isfile`` checks) when nothing is queued.
        """
        # Decrypted backups a hard-killed WinZapp left in %TEMP%, on a worker.
        try:
            sweep_leftover_decrypted_dirs_in_background()
        except Exception:
            logging.exception("[local-import] sweeping leftover decrypted backups failed")
        try:
            own = data_path()
            if not (has_pending_undo(own) or has_pending_import(own)):
                return
            os.makedirs(own, exist_ok=True)
            if merge_may_run_at_startup(own):
                # The import waits for prepare_sync, which merges the other
                # copy first and then imports. Undoing an earlier import does
                # not depend on the merge, so it still happens now.
                logging.info("[local-import] a merge may run first: the import waits for it")
                self._run_local_import_undo_at_startup()
                return
            if not getattr(self, "key", None):
                self.generate_secret_key()
                self.key = self.retrieve_secret_key()
            self._run_local_history_import_at_startup()
        except Exception:
            logging.exception("[local-import] early startup local import check failed")

    def _run_local_import_undo_at_startup(self) -> None:
        """Undo a queued import, if one is queued. Never raises."""
        try:
            own = data_path()
            undo_file = consume_pending_undo(own)
            if undo_file:
                self._apply_local_import_undo(own, undo_file, self.i18n)
        except Exception:
            logging.exception("[local-import] startup undo failed")

    def _run_local_history_import_at_startup(self) -> None:
        """Execute any queued undo or local import before ``DatabaseBridge`` opens.

        Never raises: any failure must still let the account open normally.
        """
        try:
            own = data_path()
            i18n = self.i18n

            undo_file = consume_pending_undo(own)
            if undo_file:
                self._apply_local_import_undo(own, undo_file, i18n)

            request = consume_pending_import(own, self.key)
            if request is None:
                return
            self._execute_startup_local_import(own, request, i18n)
        except Exception:
            logging.exception("[local-import] startup local import failed")

    def _apply_local_import_undo(self, own: str, backup_filename: str, i18n) -> None:
        outcome: dict = {}
        start_text = i18n.t("local_import_undo_progress_starting")
        dlg = _LocalImportProgressDialog(
            self,
            self,
            title=i18n.t("local_import_undo_progress_title"),
            starting_text=start_text,
            gauge_name=i18n.t("local_import_undo_gauge_name"),
            cancellable=False,
        )
        worker_done = threading.Event()
        last_ui_ts = [0.0]
        last_pct = [-1]
        last_spoken_pct = [-10]

        def _close_modal() -> None:
            if hasattr(dlg, "_closing"):
                dlg._closing = True
            try:
                is_modal = dlg.IsModal() if hasattr(dlg, "IsModal") else True
                if is_modal:
                    dlg.EndModal(wx.ID_OK)
            except RuntimeError:
                return

        def on_undo_progress(percent: int) -> None:
            pct = max(0, min(100, int(percent)))
            now = time.monotonic()
            force_ui = (last_ui_ts[0] == 0.0) or (pct == 100)
            if pct > last_pct[0] and (force_ui or (now - last_ui_ts[0]) >= 0.20):
                last_pct[0] = pct
                last_ui_ts[0] = now
                label = i18n.t("local_import_undo_progress_detail").format(percent=pct)
                wx.CallAfter(dlg.update_status, label, pct)
                if pct < 100 and pct - last_spoken_pct[0] >= 10:
                    last_spoken_pct[0] = pct
                    wx.CallAfter(self.speak_output.output, label)

        def worker() -> None:
            try:
                undo_import_from_backup(own, backup_filename, progress_cb=on_undo_progress)
                outcome["ok"] = True
            except LocalImportError as err:
                logging.warning("[local-import] undo refused: %s", err.code)
                outcome["error_code"] = err.code
            except Exception:
                logging.exception("[local-import] undo failed")
                outcome["error_code"] = "generic"
            finally:
                worker_done.set()
                wx.CallAfter(_close_modal)

        self.speak_output.output(start_text)
        thread = threading.Thread(target=worker, daemon=True, name="local-history-undo")
        thread.start()
        try:
            if not worker_done.is_set():
                dlg.ShowModal()
        finally:
            if hasattr(dlg, "_closing"):
                dlg._closing = True
            thread.join(timeout=5.0)
            dlg.Destroy()

        if outcome.get("ok"):
            self.speak_output.output(i18n.t("local_import_undo_done"))
            wx.MessageBox(
                i18n.t("local_import_undo_done"),
                self.app_name,
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
            return

        code = outcome.get("error_code", "generic")
        err_key = error_message_key(code) if code != "generic" else "local_import_err_generic"
        wx.MessageBox(
            i18n.t(err_key),
            self.app_name,
            wx.OK | wx.ICON_ERROR,
            self,
        )

    def _execute_startup_local_import(self, own: str, request, i18n) -> None:
        cancel_event = threading.Event()
        outcome: dict = {}
        dlg = _LocalImportProgressDialog(self, self, cancel_event)
        has_media = bool(request.include_media and request.media_kinds)
        is_filtered = has_active_filters(request)
        last_spoken_pct = [-5]
        last_spoken_count = [-5000]
        last_ui_ts = [0.0]
        last_ui_state = [("", -2)]
        worker_done = threading.Event()

        def _close_modal() -> None:
            if hasattr(dlg, "_closing"):
                dlg._closing = True
            try:
                is_modal = dlg.IsModal() if hasattr(dlg, "IsModal") else True
                if is_modal:
                    dlg.EndModal(wx.ID_OK)
            except RuntimeError:
                return

        def on_progress(processed: int, total: int, copied_media: int = 0, matched: int = 0) -> None:
            text, pct = format_import_progress(
                processed,
                total,
                copied_media,
                has_media,
                i18n.t,
                filtered=is_filtered,
                matched=matched,
            )
            now = time.monotonic()
            state = (text, pct)
            force_ui = (last_ui_ts[0] == 0.0) or (pct == 100)
            if state != last_ui_state[0] and (force_ui or (now - last_ui_ts[0]) >= 0.20):
                last_ui_ts[0] = now
                last_ui_state[0] = state
                wx.CallAfter(dlg.update_status, text, pct)
            if pct >= 0:
                if pct < 100 and pct - last_spoken_pct[0] >= 5:
                    last_spoken_pct[0] = pct
                    wx.CallAfter(self.speak_output.output, text)
            elif processed - last_spoken_count[0] >= 5000:
                last_spoken_count[0] = processed
                wx.CallAfter(self.speak_output.output, text)

        def worker() -> None:
            try:
                outcome["result"] = run_import(
                    own,
                    self.key,
                    request,
                    progress_cb=on_progress,
                    cancel_check=cancel_event.is_set,
                )
            except LocalImportError as err:
                outcome["error"] = err
                outcome["error_code"] = err.code
            except Exception:
                logging.exception("[local-import] import worker failed")
                outcome["error_code"] = "generic"
            finally:
                # The import is the last reader of the backup: drop the
                # decrypted copy now, here, once nothing has it open.
                release_decrypted_caches()
                worker_done.set()
                wx.CallAfter(_close_modal)

        self.speak_output.output(i18n.t("local_import_progress_starting"))
        thread = threading.Thread(target=worker, daemon=True, name="local-history-import")
        thread.start()
        try:
            if not worker_done.is_set():
                dlg.ShowModal()
        finally:
            if hasattr(dlg, "_closing"):
                dlg._closing = True
            cancel_event.set()
            thread.join(timeout=5.0)
            dlg.Destroy()

        if "result" in outcome:
            res = outcome["result"]
            if res.added_messages == 0 and res.copied_media > 0:
                summary = i18n.t("local_import_done_media_only").format(
                    media=res.copied_media,
                )
            elif res.added_messages == 0 and res.copied_media == 0 and res.skipped_messages > 0:
                summary = i18n.t("local_import_done_nothing_new").format(
                    skipped=res.skipped_messages,
                )
            else:
                summary = i18n.t("local_import_done").format(
                    messages=res.added_messages,
                    chats=res.added_chats,
                    media=res.copied_media,
                )
            self.speak_output.output(summary)
            wx.MessageBox(summary, self.app_name, wx.OK | wx.ICON_INFORMATION, self)
            return

        err_obj = outcome.get("error")
        code = outcome.get("error_code", "generic")
        msg = format_import_error(err_obj, i18n.t) if err_obj is not None else i18n.t(error_message_key(code))
        icon = wx.ICON_INFORMATION if code == "cancelled" else wx.ICON_WARNING
        self.speak_output.output(msg)
        wx.MessageBox(msg, self.app_name, wx.OK | icon, self)
