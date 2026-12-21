"""The sticker picker: choose a sticker to send to the open conversation.

A source list (favourites, recent, then each pack of WhatsApp's sticker store)
and the stickers of the chosen source, each read as its emojis or WhatsApp's
description, then animated / with sound (core/stickers.descriptor_line).
Enter or Send closes the window with the chosen sticker in `chosen`; the
conversation sends it (ui/conversation_panel/sticker_sending.py). Add to and
Remove from favourites, and Remove from recent (also the Delete key in those
two lists), act at once through the engine and stay in the window.

Everything that reaches the network runs on a worker thread and comes back
with wx.CallAfter; a source is loaded once per opening of the window. What
the window shows is decided in core/sticker_picker.py.
"""

import logging
import threading

import wx

from core import sticker_store
from core.sticker_picker import (
    FAVORITES, RECENT, error_key, favorite_hashes, is_favorite, source_at, source_key,
    source_labels, sticker_rows, with_favorite, without,
)
from core.type_ahead_controls import TypeAheadChoice, TypeAheadListBox
from ui.dialogs.labelled_control import add_labelled


class StickerPickerDialog(wx.Dialog):
    def __init__(self, parent, main_window):
        self._mw = main_window
        self._i18n = i18n = main_window.i18n
        self._packs = []
        self._loaded = {}          # source key -> stickers
        self._errors = {}          # source key -> catalog key of what failed
        self._loading = set()      # source keys being read
        self._stickers = []        # what the list shows now
        self._favorites = None     # None until read
        self.chosen = None
        super().__init__(parent, title=i18n.t("sticker_picker_title"), size=(560, 460),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        sizer = wx.BoxSizer(wx.VERTICAL)
        self._source = add_labelled(
            self, sizer, i18n.t("sticker_source"),
            lambda: TypeAheadChoice(self, choices=source_labels([], i18n)))
        self._source.SetSelection(0)
        self._source.Bind(wx.EVT_CHOICE, lambda event: self._show_source())
        self._list = add_labelled(self, sizer, i18n.t("sticker_list"),
                                  lambda: TypeAheadListBox(self, style=wx.LB_SINGLE), 1)
        self._list.Bind(wx.EVT_LISTBOX, lambda event: self._update_buttons())
        self._list.Bind(wx.EVT_LISTBOX_DCLICK, lambda event: self._send())
        self._list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self._send_button = wx.Button(self, wx.ID_OK, label=i18n.t("sticker_send"))
        self._add_button = wx.Button(self, label=i18n.t("sticker_favorite_add"))
        self._remove_button = wx.Button(self, label=i18n.t("sticker_favorite_remove"))
        self._forget_button = wx.Button(self, label=i18n.t("sticker_recent_remove"))
        close = wx.Button(self, wx.ID_CANCEL, label=i18n.t("close"))
        self._send_button.Bind(wx.EVT_BUTTON, lambda event: self._send())
        self._add_button.Bind(wx.EVT_BUTTON, lambda event: self._set_favorite(True))
        self._remove_button.Bind(wx.EVT_BUTTON, lambda event: self._set_favorite(False))
        self._forget_button.Bind(wx.EVT_BUTTON, lambda event: self._forget_recent())
        for button in (self._send_button, self._add_button, self._remove_button,
                       self._forget_button, close):
            buttons.Add(button, 0, wx.ALL, 4)
        sizer.Add(buttons, 0, wx.EXPAND | wx.ALL, 4)
        self.SetSizer(sizer)
        self._send_button.SetDefault()
        self._load(FAVORITES)
        self._load_packs()
        self._show_source()
        self._list.SetFocus()
        self.CentreOnParent()

    # ── loading ───────────────────────────────────────────────────────────

    def _in_background(self, work, done):
        """Run `work()` on a thread; `done(result, error)` back on the UI
        thread, unless the window was closed meanwhile."""
        def run():
            try:
                result, error = work(), None
            except Exception as exc:           # shown, never raised
                logging.info("[stickers] %s", type(exc).__name__)
                result, error = None, exc
            wx.CallAfter(lambda: self and done(result, error))
        threading.Thread(target=run, daemon=True, name="sticker-picker").start()

    def _fetch(self, source):
        if source == FAVORITES:
            return self._mw.list_favorite_stickers()
        if source == RECENT:
            return self._mw.list_recent_stickers()
        return sticker_store.fetch_pack(source, self._i18n.language)

    def _load(self, source):
        key = source_key(source)
        if key in self._loaded or key in self._errors or key in self._loading:
            return
        self._loading.add(key)

        def done(stickers, error):
            self._loading.discard(key)
            if error is not None:
                self._errors[key] = error_key(getattr(error, "code", ""), "sticker_error_load")
            else:
                self._loaded[key] = list(stickers or ())
                if source == FAVORITES:
                    self._favorites = self._loaded[key]
            if source_key(self._current_source()) == key:
                self._show_source()
            else:
                self._update_buttons()
        self._in_background(lambda: self._fetch(source), done)

    def _load_packs(self):
        def done(packs, error):
            if error is not None or not packs:
                return              # the store is optional: favourites and recent stay
            selection = self._source.GetSelection()
            self._packs = list(packs)
            self._source.Freeze()
            try:
                self._source.Set(source_labels(self._packs, self._i18n))
                self._source.SetSelection(max(selection, 0))
            finally:
                self._source.Thaw()
        self._in_background(lambda: sticker_store.fetch_packs(self._i18n.language), done)

    # ── rows ──────────────────────────────────────────────────────────────

    def _current_source(self):
        return source_at(self._source.GetSelection(), self._packs)

    def _show_source(self):
        source = self._current_source()
        if source is None:
            return
        key = source_key(source)
        self._load(source)
        self._stickers = list(self._loaded.get(key, ()))
        if self._stickers:
            rows = sticker_rows(self._stickers, self._i18n)
        elif key in self._errors:
            rows = [self._i18n.t(self._errors[key])]
        elif key in self._loaded:
            rows = [self._i18n.t("sticker_list_empty")]
        else:
            rows = [self._i18n.t("loading")]
        index = max(self._list.GetSelection(), 0)
        self._list.Freeze()
        try:
            self._list.Set(rows)
            self._list.SetSelection(min(index, len(rows) - 1))
        finally:
            self._list.Thaw()
        self._update_buttons()

    def _selected(self):
        index = self._list.GetSelection()
        return self._stickers[index] if 0 <= index < len(self._stickers) else None

    def _update_buttons(self):
        sticker = self._selected()
        known = self._favorites is not None
        favorite = known and is_favorite(sticker, favorite_hashes(self._favorites))
        self._send_button.Enable(sticker is not None)
        self._add_button.Enable(sticker is not None and known and not favorite)
        self._remove_button.Enable(sticker is not None and known and favorite)
        self._forget_button.Enable(sticker is not None and self._current_source() == RECENT)

    # ── actions ───────────────────────────────────────────────────────────

    def _send(self):
        sticker = self._selected()
        if sticker is None:
            return
        self.chosen = sticker
        self.EndModal(wx.ID_OK)

    def _on_list_key(self, event):
        if event.GetKeyCode() in (wx.WXK_DELETE, wx.WXK_NUMPAD_DELETE) and not event.HasAnyModifiers():
            source = self._current_source()
            if source == FAVORITES:
                self._set_favorite(False)
                return
            if source == RECENT:
                self._forget_recent()
                return
        event.Skip()

    def _set_favorite(self, favorite):
        sticker = self._selected()
        if sticker is None or self._favorites is None:
            return

        def done(_result, error):
            if error is not None:
                self._mw.output(self._i18n.t(error_key(getattr(error, "code", ""),
                                                       "sticker_error_favorite")))
                return
            self._favorites = with_favorite(self._favorites, sticker, favorite)
            self._loaded[source_key(FAVORITES)] = self._favorites
            self._mw.output(self._i18n.t("sticker_favorite_added" if favorite
                                         else "sticker_favorite_removed"))
            if self._current_source() == FAVORITES:
                self._show_source()
            else:
                self._update_buttons()
        self._in_background(lambda: self._mw.set_sticker_favorite(favorite, sticker=sticker), done)

    def _forget_recent(self):
        sticker = self._selected()
        if sticker is None or self._current_source() != RECENT:
            return

        def done(_result, error):
            if error is not None:
                self._mw.output(self._i18n.t(error_key(getattr(error, "code", ""),
                                                       "sticker_error_recent")))
                return
            key = source_key(RECENT)
            self._loaded[key] = without(self._loaded.get(key), sticker.get("filehash"))
            self._mw.output(self._i18n.t("sticker_recent_removed"))
            if self._current_source() == RECENT:
                self._show_source()
        self._in_background(lambda: self._mw.forget_recent_sticker(sticker.get("filehash", "")),
                            done)
