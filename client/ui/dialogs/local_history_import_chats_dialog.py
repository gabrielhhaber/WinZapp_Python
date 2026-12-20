"""Accessible modal dialog for selecting backup conversations to import.

Follows WinZapp's native Forward conversation-picker pattern
(``ui/conversation_panel/forwarding.py``): a lightweight single-selection
``TypeAheadListBox`` with a JID-keyed selection set, ``Ctrl+Space`` /
``Space`` (in selection mode) / ``Shift+Arrows`` / ``Shift+Home`` /
``Shift+End`` / ``Ctrl+Shift+Space``, selection sounds, spoken mode
announcements, and the user's configured selected marker — without the
5-target forwarding limit.
"""

from __future__ import annotations

import logging
import threading
import time

import wx

from core.local_history_import import (
    ImportRequest,
    LocalImportError,
    SourceChatSummary,
    list_source_chats,
)
from core.local_history_import.filters import (
    ALL_CHAT_SORTS,
    CHAT_SORT_RECENT,
    apply_range_selection,
    filter_and_sort_source_chats,
    resolve_confirmed_chat_jids,
    resolve_date_format,
    toggle_all_visible_selection,
)
from core.local_history_import.ui_helpers import (
    format_import_error,
    format_source_chat_label,
)
from core.type_ahead_controls import TypeAheadChoice, TypeAheadListBox
from core.utils import append_selected_marker
from ui.conversation_panel.forwarding import focus_first_result
from ui.conversation_panel.selection_rules import (
    toggle_jid_selection,
    visible_jid_selected,
)
from ui.debounced_search import bind_debounced_search

_SORT_LABEL_KEYS = (
    "local_import_chats_sort_recent",
    "local_import_chats_sort_messages",
    "local_import_chats_sort_name",
)


class LocalImportChatsDialog(wx.Dialog):
    """Searchable, sortable Forward-style picker of conversations in a backup."""

    def __init__(
        self,
        parent,
        main_window,
        source_request: ImportRequest,
        selected_jids=(),
        cached_chats: list[SourceChatSummary] | None = None,
        existing_chat_names: dict[str, str] | None = None,
    ):
        self._mw = main_window
        self._conv_panel = getattr(main_window, "conversations_panel", None)
        self._selection_sound = getattr(self._conv_panel, "selection_sound", None)
        self._source_request = source_request
        self._all_chats: list[SourceChatSummary] = list(cached_chats or ())
        self._visible_chats: list[SourceChatSummary] = []
        self._row_labels: dict[str, str] = {}
        self._existing_chat_names: dict[str, str] = dict(existing_chat_names or {})
        self._selected_jids: set[str] = {
            str(j) for j in (selected_jids or ()) if str(j)
        }
        self._confirmed_jids: list[str] | None = None
        self._explicitly_cleared = False
        self._loaded_from_source = cached_chats is not None
        self._cancel_event = threading.Event()
        self._loading = False
        self._last_load_pct = -1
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
        self._search_ctrl = wx.TextCtrl(
            self, style=wx.TE_PROCESS_ENTER | wx.TE_DONTWRAP
        )
        self._search_ctrl.SetHint(i18n.t("search_conversations"))
        self._search_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_search_key)
        self._search_ctrl.Bind(wx.EVT_TEXT_ENTER, self._on_search_enter)
        sizer.Add(self._search_ctrl, 0, wx.EXPAND | wx.ALL, 8)

        self._sort_label = wx.StaticText(
            self, label=i18n.t("local_import_chats_sort_label")
        )
        sizer.Add(self._sort_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._sort_choice = TypeAheadChoice(
            self, choices=[i18n.t(k) for k in _SORT_LABEL_KEYS]
        )
        self._sort_choice.SetSelection(0)
        self._sort_choice.Bind(wx.EVT_CHOICE, self._on_sort_changed)
        sizer.Add(self._sort_choice, 0, wx.EXPAND | wx.ALL, 8)

        self._list_label = wx.StaticText(
            self, label=i18n.t("local_import_chats_list_label")
        )
        sizer.Add(self._list_label, 0, wx.LEFT | wx.RIGHT, 8)
        self._chats_list = TypeAheadListBox(
            self, choices=[], style=wx.LB_SINGLE, size=(-1, 240)
        )
        self._chats_list.Bind(wx.EVT_LISTBOX, self._on_listbox_select)
        self._chats_list.Bind(wx.EVT_KEY_DOWN, self._on_list_key_down)
        sizer.Add(self._chats_list, 1, wx.EXPAND | wx.ALL, 8)

        # Status line placed before buttons (not before a captioned input).
        self._status_label = wx.StaticText(self, label="")
        sizer.Add(self._status_label, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self._load_gauge = wx.Gauge(
            self, range=100, style=wx.GA_HORIZONTAL | wx.GA_SMOOTH
        )
        self._load_gauge.SetName(i18n.t("local_import_chats_gauge_name"))
        self._load_gauge.Hide()
        sizer.Add(self._load_gauge, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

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
        self._ok_btn.Bind(wx.EVT_BUTTON, self._on_ok)
        self._cancel_btn = wx.Button(self, wx.ID_CANCEL, i18n.t("cancel"))
        self._cancel_btn.Bind(wx.EVT_BUTTON, self._on_close)
        actions.Add(self._ok_btn, 0, wx.RIGHT, 8)
        actions.Add(self._cancel_btn, 0)
        sizer.Add(actions, 0, wx.ALL | wx.ALIGN_RIGHT, 8)

        self._search_debouncer = bind_debounced_search(
            self._search_ctrl, self._on_search_debounced
        )

        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.SetSizer(sizer)
        self.SetMinSize((580, 460))
        self.Fit()
        self.CentreOnParent()

        if self._loaded_from_source:
            self._build_row_labels()
            self._set_controls_enabled(True)
            self._render_chats()
            self._update_status_label()
            self._search_ctrl.SetFocus()
        else:
            self._set_controls_enabled(False)
            self._last_load_pct = 0
            self._load_gauge.SetValue(0)
            self._load_gauge.Show(True)
            self._status_label.SetLabel(i18n.t("local_import_chats_loading"))
            self.Layout()
            self.Fit()
            self._speak(i18n.t("local_import_chats_loading"), interrupt=False)
            self._cancel_btn.SetFocus()
            self._start_load()

    def get_loaded_chats(self) -> list[SourceChatSummary] | None:
        return list(self._all_chats) if self._loaded_from_source else None

    def get_selected_jids(self) -> list[str]:
        if self._confirmed_jids is not None:
            return list(self._confirmed_jids)
        return resolve_confirmed_chat_jids(
            self._all_chats, self._selected_jids, self._visible_chats, -1, True
        )

    def get_selected_alias_map(self) -> dict[str, tuple[str, ...]]:
        confirmed = set(self.get_selected_jids())
        return {
            chat.jid: (chat.aliases if chat.aliases else (chat.jid,))
            for chat in self._all_chats
            if chat.jid in confirmed
        }

    def _speak(self, text: str, interrupt: bool = True) -> None:
        if not text:
            return
        out = getattr(self._mw, "output", None)
        if callable(out):
            out(text, interrupt=interrupt)
            return
        speaker = getattr(self._mw, "speak_output", None)
        if speaker is not None:
            speaker.output(text)

    def _play_selection_sound(self) -> None:
        if self._selection_sound is not None:
            self._selection_sound.play()

    def _selection_mode_enabled(self) -> bool:
        conv = self._conv_panel
        helper = getattr(conv, "_selection_mode_enabled", None)
        if callable(helper):
            return bool(helper())
        settings = getattr(self._mw, "settings", {}) or {}
        return bool(settings.get("user_interface", {}).get("space_selects_in_selection_mode", True))

    def _selection_mode_announcement(
        self, base: str, was_active: bool, is_active: bool
    ) -> str:
        conv = self._conv_panel
        helper = getattr(conv, "_selection_mode_announcement", None)
        if callable(helper):
            return str(helper(base, was_active, is_active))
        if not self._selection_mode_enabled():
            return base
        i18n = self._mw.i18n
        if is_active and not was_active:
            return f"{base}. {i18n.t('selection_mode_on')}"
        if was_active and not is_active:
            return f"{base}. {i18n.t('selection_mode_off')}"
        return base

    def _selected_sort(self) -> str:
        idx = self._sort_choice.GetSelection()
        if 0 <= idx < len(ALL_CHAT_SORTS):
            return ALL_CHAT_SORTS[idx]
        return CHAT_SORT_RECENT

    def _jid_at(self, idx: int) -> str:
        if 0 <= idx < len(self._visible_chats):
            return self._visible_chats[idx].jid
        return ""

    def _row_text(self, idx: int) -> str:
        chat = self._visible_chats[idx]
        base = self._row_labels.get(chat.jid) or chat.display_name
        is_selected = chat.jid in self._selected_jids
        settings = getattr(self._mw, "settings", {}) or {}
        position = settings.get("user_interface", {}).get(
            "selected_announcement_position", "end"
        )
        return append_selected_marker(
            base, self._mw.i18n.t("selected_suffix"), position, is_selected
        )

    def _refresh_row(self, idx: int) -> None:
        if 0 <= idx < self._chats_list.GetCount():
            self._chats_list.SetString(idx, self._row_text(idx))

    def _selection_visible(self) -> bool:
        return visible_jid_selected(
            self._selected_jids, (c.jid for c in self._visible_chats)
        )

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

    def _build_row_labels(self) -> None:
        i18n = self._mw.i18n
        date_fmt = resolve_date_format(i18n.t)
        self._row_labels = {
            chat.jid: format_source_chat_label(chat, i18n.t, date_fmt=date_fmt)
            for chat in self._all_chats
        }

    def _on_char_hook(self, event) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self._search_debouncer.cancel()
            self._cancel_event.set()
            self.EndModal(wx.ID_CANCEL)
            return
        event.Skip()

    def _on_close(self, event) -> None:
        self._search_debouncer.cancel()
        self._cancel_event.set()
        self.EndModal(wx.ID_CANCEL)

    def _start_load(self) -> None:
        self._loading = True
        i18n = self._mw.i18n
        existing = set(getattr(self._mw, "chats", {}).keys())
        lids = dict(getattr(self._mw, "_lid_to_phone", {}))
        existing_names = self._existing_chat_names
        req = self._source_request
        cancel_event = self._cancel_event
        last_ui_ts = [0.0]
        last_sent_pct = [0]

        def on_load_progress(percent: int) -> None:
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
            wx.CallAfter(self._update_load_progress, pct)

        def work() -> None:
            try:
                chats = list_source_chats(
                    req,
                    existing_chats=existing,
                    lid_to_phone=lids,
                    existing_chat_names=existing_names,
                    cancel_check=cancel_event.is_set,
                    progress_cb=on_load_progress,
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

    def _update_load_progress(self, percent: int) -> None:
        if not self._loading or self._cancel_event.is_set():
            return
        pct = max(0, min(100, int(percent)))
        if pct <= getattr(self, "_last_load_pct", -1):
            return
        self._last_load_pct = pct
        gauge = getattr(self, "_load_gauge", None)
        if gauge is None:
            return
        try:
            gauge.SetValue(pct)
        except RuntimeError:
            return

    def _finish_load(
        self, chats: list[SourceChatSummary] | None, err_text: str | None
    ) -> None:
        self._loading = False
        if self._cancel_event.is_set():
            return
        i18n = self._mw.i18n
        try:
            gauge = getattr(self, "_load_gauge", None)
            if err_text is not None or chats is None:
                if gauge is not None:
                    gauge.Show(False)
                    if hasattr(self, "Layout"):
                        self.Layout()
                msg = err_text or i18n.t("local_import_err_generic")
                self._status_label.SetLabel(msg)
                self._speak(msg, interrupt=True)
                wx.MessageBox(msg, self._mw.app_name, wx.OK | wx.ICON_WARNING, self)
                self.EndModal(wx.ID_CANCEL)
                return

            if gauge is not None:
                gauge.SetValue(100)
                gauge.Show(False)
                if hasattr(self, "Layout"):
                    self.Layout()
            self._all_chats = list(chats)
            self._build_row_labels()
            self._loaded_from_source = True
            valid_jids = {c.jid for c in self._all_chats}
            self._selected_jids.intersection_update(valid_jids)
            self._set_controls_enabled(True)
            self._render_chats()
            self._update_status_label()
            loaded_msg = i18n.t("local_import_chats_loaded").format(
                count=len(self._all_chats)
            )
            self._speak(loaded_msg, interrupt=False)
            self._search_ctrl.SetFocus()
        except RuntimeError:
            return  # dialog closed while loading

    def _render_chats(self) -> None:
        query = self._search_ctrl.GetValue()
        sort_by = self._selected_sort()
        self._visible_chats = filter_and_sort_source_chats(
            self._all_chats, query=query, sort_by=sort_by
        )
        texts = [self._row_text(i) for i in range(len(self._visible_chats))]
        self._chats_list.Freeze()
        try:
            self._chats_list.Set(texts)
            if texts:
                self._chats_list.SetSelection(0)
        finally:
            self._chats_list.Thaw()

    def _update_status_label(self) -> None:
        if (
            self._loaded_from_source
            and self._search_ctrl.GetValue().strip()
            and not self._visible_chats
        ):
            msg = self._mw.i18n.t("local_import_chats_no_match").format(
                selected=len(self._selected_jids),
                total=len(self._all_chats),
            )
        else:
            msg = self._mw.i18n.t("local_import_chats_selected_count").format(
                selected=len(self._selected_jids),
                total=len(self._all_chats),
            )
        self._status_label.SetLabel(msg)

    def _on_search_debounced(self) -> None:
        if not self._loaded_from_source:
            return
        self._render_chats()
        self._update_status_label()
        if self._search_ctrl.GetValue().strip() and not self._visible_chats:
            self._speak(self._status_label.GetLabel(), interrupt=True)

    def _on_search_key(self, event) -> None:
        if event.GetKeyCode() == wx.WXK_DOWN:
            self._search_debouncer.flush()
            focus_first_result(event, self._chats_list)
            return
        event.Skip()

    def _on_search_enter(self, event=None) -> None:
        self._search_debouncer.flush()
        if self._visible_chats:
            if self._chats_list.GetCount() > 0:
                self._chats_list.SetSelection(0)
            self._chats_list.SetFocus()
            return
        self._speak(self._status_label.GetLabel(), interrupt=True)

    def _on_sort_changed(self, event=None) -> None:
        if not self._loaded_from_source:
            return
        self._search_debouncer.cancel()
        self._render_chats()
        self._update_status_label()

    def _on_listbox_select(self, event) -> None:
        jid = self._jid_at(self._chats_list.GetSelection())
        if jid and jid in self._selected_jids:
            self._play_selection_sound()
        event.Skip()

    def _toggle_at(self, row: int) -> bool:
        jid = self._jid_at(row)
        if not jid:
            return False
        was_active = self._selection_visible()
        now_selected, _ = toggle_jid_selection(self._selected_jids, jid)
        if now_selected:
            self._explicitly_cleared = False
            self._play_selection_sound()
        elif not self._selected_jids:
            self._explicitly_cleared = True
        self._refresh_row(row)
        self._update_status_label()
        self._speak(
            self._selection_mode_announcement(
                self._mw.i18n.t("selected" if now_selected else "unselected"),
                was_active,
                self._selection_visible(),
            ),
            interrupt=True,
        )
        return True

    def _on_list_key_down(self, event) -> None:
        if self._conv_panel is not None:
            from ui.shortcut_bindings import command_key_event

            event = command_key_event(self._conv_panel, "chat_selection", event)
        key = event.GetKeyCode()
        ctrl = event.ControlDown()
        shift = event.ShiftDown()
        count = self._chats_list.GetCount()
        focus = self._chats_list.GetSelection()
        i18n = self._mw.i18n

        if shift and key in (wx.WXK_DOWN, wx.WXK_NUMPAD_DOWN, wx.WXK_UP, wx.WXK_NUMPAD_UP):
            step = 1 if key in (wx.WXK_DOWN, wx.WXK_NUMPAD_DOWN) else -1
            if focus < 0:
                target = 0 if step > 0 else count - 1
            else:
                target = focus + step
            if 0 <= target < count:
                jid = self._jid_at(target)
                self._chats_list.SetSelection(target)
                if jid and jid not in self._selected_jids:
                    was_active = self._selection_visible()
                    self._selected_jids.add(jid)
                    self._explicitly_cleared = False
                    self._refresh_row(target)
                    self._update_status_label()
                    self._play_selection_sound()
                    self._speak(
                        self._selection_mode_announcement(
                            i18n.t("selected"), was_active, self._selection_visible()
                        ),
                        interrupt=True,
                    )
            return

        if shift and key in (
            wx.WXK_HOME,
            wx.WXK_NUMPAD_HOME,
            wx.WXK_END,
            wx.WXK_NUMPAD_END,
        ):
            to_end = key in (wx.WXK_END, wx.WXK_NUMPAD_END)
            if count > 0:
                focus0 = focus if focus >= 0 else 0
                lo, hi = (focus0, count - 1) if to_end else (0, focus0)
                was_active = self._selection_visible()
                newly = apply_range_selection(
                    self._selected_jids, (c.jid for c in self._visible_chats), lo, hi
                )
                self._chats_list.SetSelection(count - 1 if to_end else 0)
                if newly:
                    self._explicitly_cleared = False
                    self._chats_list.Freeze()
                    try:
                        for i in newly:
                            self._refresh_row(i)
                    finally:
                        self._chats_list.Thaw()
                    self._update_status_label()
                    self._play_selection_sound()
                    self._speak(
                        self._selection_mode_announcement(
                            i18n.t("selected"), was_active, self._selection_visible()
                        ),
                        interrupt=True,
                    )
            return

        if ctrl and shift and key == wx.WXK_SPACE:
            was_active = self._selection_visible()
            all_now, changed = toggle_all_visible_selection(
                self._selected_jids, (c.jid for c in self._visible_chats)
            )
            if changed:
                if all_now:
                    self._explicitly_cleared = False
                    self._play_selection_sound()
                elif not self._selected_jids:
                    self._explicitly_cleared = True
                self._chats_list.Freeze()
                try:
                    for i in changed:
                        self._refresh_row(i)
                finally:
                    self._chats_list.Thaw()
                self._update_status_label()
                self._speak(
                    self._selection_mode_announcement(
                        i18n.t("all_selected" if all_now else "all_unselected"),
                        was_active,
                        self._selection_visible(),
                    ),
                    interrupt=True,
                )
            return

        if ctrl and not shift and key == wx.WXK_SPACE:
            self._toggle_at(focus)
            return

        if (
            key == wx.WXK_SPACE
            and not ctrl
            and not shift
            and self._selection_mode_enabled()
            and self._selection_visible()
        ):
            if self._toggle_at(focus):
                return

        event.Skip()  # Arrows, letter type-ahead, Enter: native behavior

    def _on_check_visible(self, event=None) -> None:
        was_active = self._selection_visible()
        newly = apply_range_selection(
            self._selected_jids,
            (c.jid for c in self._visible_chats),
            0,
            len(self._visible_chats) - 1,
        )
        if newly:
            self._explicitly_cleared = False
            self._play_selection_sound()
            self._chats_list.Freeze()
            try:
                for i in newly:
                    self._refresh_row(i)
            finally:
                self._chats_list.Thaw()
        self._update_status_label()
        self._speak(
            self._selection_mode_announcement(
                self._mw.i18n.t("all_selected"), was_active, self._selection_visible()
            ),
            interrupt=True,
        )

    def _on_uncheck_visible(self, event=None) -> None:
        was_active = self._selection_visible()
        changed = []
        for i, chat in enumerate(self._visible_chats):
            if chat.jid in self._selected_jids:
                self._selected_jids.discard(chat.jid)
                changed.append(i)
        if changed:
            self._chats_list.Freeze()
            try:
                for i in changed:
                    self._refresh_row(i)
            finally:
                self._chats_list.Thaw()
        if not self._selected_jids:
            self._explicitly_cleared = True
        self._update_status_label()
        self._speak(
            self._selection_mode_announcement(
                self._mw.i18n.t("all_unselected"), was_active, self._selection_visible()
            ),
            interrupt=True,
        )

    def _on_clear_selection(self, event=None) -> None:
        was_active = self._selection_visible()
        self._selected_jids.clear()
        self._explicitly_cleared = True
        self._chats_list.Freeze()
        try:
            for i in range(self._chats_list.GetCount()):
                self._refresh_row(i)
        finally:
            self._chats_list.Thaw()
        self._update_status_label()
        self._speak(
            self._selection_mode_announcement(
                self._mw.i18n.t("all_unselected"), was_active, False
            ),
            interrupt=True,
        )

    def _on_ok(self, event=None) -> None:
        self._search_debouncer.flush()
        focus = self._chats_list.GetSelection()
        self._confirmed_jids = resolve_confirmed_chat_jids(
            self._all_chats,
            self._selected_jids,
            self._visible_chats,
            focus,
            self._explicitly_cleared,
        )
        self._search_debouncer.cancel()
        self.EndModal(wx.ID_OK)
