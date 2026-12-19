"""Accessible modal dialog for selecting specific backup conversations to import."""

from __future__ import annotations

import logging
import threading

import wx

from core.checklist_control import ChecklistCtrl
from core.local_history_import import (
    ImportRequest,
    LocalImportError,
    SourceChatSummary,
    list_source_chats,
)
from core.local_history_import.filters import (
    ALL_CHAT_SORTS,
    CHAT_SORT_RECENT,
    filter_and_sort_source_chats,
)
from core.local_history_import.ui_helpers import (
    format_import_error,
    format_source_chat_label,
)
from core.type_ahead_controls import TypeAheadChoice

_SORT_LABEL_KEYS = (
    "local_import_chats_sort_recent",
    "local_import_chats_sort_messages",
    "local_import_chats_sort_name",
)


class LocalImportChatsDialog(wx.Dialog):
    """Searchable, sortable checklist of conversations found in a local backup."""

    def __init__(
        self,
        parent,
        main_window,
        source_request: ImportRequest,
        selected_jids=(),
        cached_chats: list[SourceChatSummary] | None = None,
    ):
        self._mw = main_window
        self._source_request = source_request
        self._all_chats: list[SourceChatSummary] = list(cached_chats or ())
        self._visible_chats: list[SourceChatSummary] = []
        self._selected_jids: set[str] = {
            str(j) for j in (selected_jids or ()) if str(j)
        }
        self._loaded_from_source = cached_chats is not None
        self._cancel_event = threading.Event()
        self._loading = False
        self._updating_list = False
        i18n = main_window.i18n

        super().__init__(
            parent,
            title=i18n.t("local_import_chats_title"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )

        sizer = wx.BoxSizer(wx.VERTICAL)

        self._search_label = wx.StaticText(
            self, label=i18n.t("local_import_chats_search_label")
        )
        sizer.Add(self._search_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self._search_ctrl = wx.TextCtrl(self, style=wx.TE_DONTWRAP)
        self._search_ctrl.Bind(wx.EVT_TEXT, self._on_filter_changed)
        sizer.Add(self._search_ctrl, 0, wx.EXPAND | wx.ALL, 8)

        self._sort_label = wx.StaticText(
            self, label=i18n.t("local_import_chats_sort_label")
        )
        sizer.Add(self._sort_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._sort_choice = TypeAheadChoice(
            self, choices=[i18n.t(k) for k in _SORT_LABEL_KEYS]
        )
        self._sort_choice.SetSelection(0)
        self._sort_choice.Bind(wx.EVT_CHOICE, self._on_filter_changed)
        sizer.Add(self._sort_choice, 0, wx.EXPAND | wx.ALL, 8)

        self._list_label = wx.StaticText(
            self, label=i18n.t("local_import_chats_list_label")
        )
        sizer.Add(self._list_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._chats_list = ChecklistCtrl(self, size=(-1, 230))
        self._chats_list.on_changed(self._on_list_toggled)
        sizer.Add(self._chats_list, 1, wx.EXPAND | wx.ALL, 8)

        # Status line placed before buttons (not before a captioned input).
        self._status_label = wx.StaticText(self, label="")
        sizer.Add(self._status_label, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        bulk_btns = wx.BoxSizer(wx.HORIZONTAL)
        self._check_visible_btn = wx.Button(
            self, label=i18n.t("local_import_chats_check_visible")
        )
        self._uncheck_visible_btn = wx.Button(
            self, label=i18n.t("local_import_chats_uncheck_visible")
        )
        self._clear_btn = wx.Button(self, label=i18n.t("local_import_chats_clear"))
        self._check_visible_btn.Bind(wx.EVT_BUTTON, self._on_check_visible)
        self._uncheck_visible_btn.Bind(wx.EVT_BUTTON, self._on_uncheck_visible)
        self._clear_btn.Bind(wx.EVT_BUTTON, self._on_clear_selection)
        bulk_btns.Add(self._check_visible_btn, 0, wx.RIGHT, 8)
        bulk_btns.Add(self._uncheck_visible_btn, 0, wx.RIGHT, 8)
        bulk_btns.Add(self._clear_btn, 0)
        sizer.Add(bulk_btns, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        actions = wx.BoxSizer(wx.HORIZONTAL)
        self._ok_btn = wx.Button(self, wx.ID_OK, i18n.t("ok"))
        self._ok_btn.SetDefault()
        self._cancel_btn = wx.Button(self, wx.ID_CANCEL, i18n.t("cancel"))
        actions.Add(self._ok_btn, 0, wx.RIGHT, 8)
        actions.Add(self._cancel_btn, 0)
        sizer.Add(actions, 0, wx.ALL | wx.ALIGN_RIGHT, 8)

        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.SetSizer(sizer)
        self.SetMinSize((580, 460))
        self.Fit()
        self.CentreOnParent()

        if self._loaded_from_source:
            self._set_controls_enabled(True)
            self._render_chats()
            self._update_status_label()
            self._search_ctrl.SetFocus()
        else:
            self._set_controls_enabled(False)
            self._status_label.SetLabel(i18n.t("local_import_chats_loading"))
            self._mw.speak_output.output(i18n.t("local_import_chats_loading"))
            self._start_load()

    def get_loaded_chats(self) -> list[SourceChatSummary] | None:
        return list(self._all_chats) if self._loaded_from_source else None

    def get_selected_jids(self) -> list[str]:
        ordered = [c.jid for c in self._all_chats if c.jid in self._selected_jids]
        seen = set(ordered)
        for jid in sorted(self._selected_jids):
            if jid not in seen:
                ordered.append(jid)
        return ordered

    def _selected_sort(self) -> str:
        idx = self._sort_choice.GetSelection()
        if 0 <= idx < len(ALL_CHAT_SORTS):
            return ALL_CHAT_SORTS[idx]
        return CHAT_SORT_RECENT

    def _set_controls_enabled(self, enabled: bool) -> None:
        for ctrl in (
            self._search_ctrl,
            self._sort_choice,
            self._chats_list,
            self._check_visible_btn,
            self._uncheck_visible_btn,
            self._clear_btn,
            self._ok_btn,
        ):
            ctrl.Enable(enabled)

    def _on_char_hook(self, event) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self._cancel_event.set()
            self.EndModal(wx.ID_CANCEL)
            return
        event.Skip()

    def _on_close(self, event) -> None:
        self._cancel_event.set()
        self.EndModal(wx.ID_CANCEL)

    def _start_load(self) -> None:
        self._loading = True
        i18n = self._mw.i18n
        existing = set(getattr(self._mw, "chats", {}).keys())
        lids = dict(getattr(self._mw, "_lid_to_phone", {}))
        existing_names = {}
        resolver = getattr(self._mw, "get_display_name", None)
        if callable(resolver):
            for jid in existing:
                try:
                    name = str(resolver(jid) or "").strip()
                except Exception:
                    name = ""
                if name and "@" not in name:
                    existing_names[jid] = name

        req = self._source_request

        def work() -> None:
            try:
                chats = list_source_chats(
                    req,
                    existing_chats=existing,
                    lid_to_phone=lids,
                    existing_chat_names=existing_names,
                    cancel_check=self._cancel_event.is_set,
                )
                wx.CallAfter(self._finish_load, chats, None)
            except LocalImportError as err:
                msg = format_import_error(err, i18n.t)
                wx.CallAfter(self._finish_load, None, msg)
            except Exception:
                logging.exception("[local-import] could not list source conversations")
                wx.CallAfter(
                    self._finish_load, None, i18n.t("local_import_err_generic")
                )

        threading.Thread(
            target=work, daemon=True, name="local-import-chats-load"
        ).start()

    def _finish_load(
        self, chats: list[SourceChatSummary] | None, err_text: str | None
    ) -> None:
        self._loading = False
        if self._cancel_event.is_set():
            return
        i18n = self._mw.i18n
        try:
            if err_text is not None or chats is None:
                self._status_label.SetLabel(err_text or i18n.t("local_import_err_generic"))
                self._mw.speak_output.output(err_text or i18n.t("local_import_err_generic"))
                wx.MessageBox(
                    err_text or i18n.t("local_import_err_generic"),
                    self._mw.app_name,
                    wx.OK | wx.ICON_WARNING,
                    self,
                )
                self.EndModal(wx.ID_CANCEL)
                return

            self._all_chats = list(chats)
            self._loaded_from_source = True
            valid_jids = {c.jid for c in self._all_chats}
            self._selected_jids.intersection_update(valid_jids)
            self._set_controls_enabled(True)
            self._render_chats()
            self._update_status_label()
            loaded_msg = i18n.t("local_import_chats_loaded").format(
                count=len(self._all_chats)
            )
            self._mw.speak_output.output(loaded_msg)
            self._search_ctrl.SetFocus()
        except RuntimeError:
            return  # dialog closed while loading

    def _render_chats(self) -> None:
        i18n = self._mw.i18n
        query = self._search_ctrl.GetValue()
        sort_by = self._selected_sort()
        self._visible_chats = filter_and_sort_source_chats(
            self._all_chats, query=query, sort_by=sort_by
        )
        self._updating_list = True
        self._chats_list.Freeze()
        try:
            self._chats_list.clear()
            for chat in self._visible_chats:
                label = format_source_chat_label(chat, i18n.t)
                self._chats_list.add_row(
                    chat.jid, label, checked=(chat.jid in self._selected_jids)
                )
        finally:
            self._chats_list.Thaw()
            self._updating_list = False

    def _update_status_label(self) -> None:
        msg = self._mw.i18n.t("local_import_chats_selected_count").format(
            selected=len(self._selected_jids),
            total=len(self._all_chats),
        )
        self._status_label.SetLabel(msg)

    def _on_filter_changed(self, event=None) -> None:
        if not self._loaded_from_source:
            return
        self._render_chats()
        self._update_status_label()

    def _on_list_toggled(self) -> None:
        if self._updating_list:
            return
        visible_jids = {c.jid for c in self._visible_chats}
        checked_visible = set(self._chats_list.get_checked())
        self._selected_jids.difference_update(visible_jids)
        self._selected_jids.update(checked_visible & visible_jids)
        self._update_status_label()

    def _on_check_visible(self, event=None) -> None:
        for chat in self._visible_chats:
            self._selected_jids.add(chat.jid)
        self._updating_list = True
        try:
            self._chats_list.set_checked(self._selected_jids)
        finally:
            self._updating_list = False
        self._update_status_label()
        self._mw.speak_output.output(self._status_label.GetLabel())

    def _on_uncheck_visible(self, event=None) -> None:
        visible_jids = {c.jid for c in self._visible_chats}
        self._selected_jids.difference_update(visible_jids)
        self._updating_list = True
        try:
            self._chats_list.set_checked(self._selected_jids)
        finally:
            self._updating_list = False
        self._update_status_label()
        self._mw.speak_output.output(self._status_label.GetLabel())

    def _on_clear_selection(self, event=None) -> None:
        self._selected_jids.clear()
        self._updating_list = True
        try:
            self._chats_list.set_checked(())
        finally:
            self._updating_list = False
        self._update_status_label()
        self._mw.speak_output.output(self._status_label.GetLabel())
