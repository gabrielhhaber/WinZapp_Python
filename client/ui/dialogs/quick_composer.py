"""The virtual buffer's quick composer: a message for the open chat.

Opened by the virtual buffer's Send message / Reply keys from another program
(main_window/virtual_buffer_compose.py), so it has no parent window: the main
window may be hidden in the tray. Enter sends, Escape closes; the caller does
the sending. The focus goes back to the program in use through *before_close*,
called while the dialog is still in front: once it hides as the active window,
Windows hands the activation to WinZapp's main window instead.

Spelling works as in the message field when *spelling* is given, a
(checker, enabled) pair: the error sound on a misspelled word typed or
reached with the caret keys, and its suggestions from the Applications key.

In a group, *mentions* (core/mention_suggestions.MentionSource) turns on the
@mention suggestions of the message field: typing "@" lists the participants
(and @all), Down moves into the list, Enter inserts the pick. The text sent is
read back with ``text()`` and the mentions with ``mentions()``.
"""

import wx

from core.emoticons import (
    caret_value_index, native_newline_width, native_position, platform_counts_utf16,
)
from core.caret_edit import delete_before_caret, insert_at_caret
from core.mention_suggestions import (
    ALL_JID, insert_suggestion, mention_matches, mention_query, prune_mentions,
)
from core.text_surrogates import SurrogateJoiner, typed_code
from core.utils import normalize_line_separators
from ui.field_editing import CARET_KEYS, edit_commands, menu_position, paste_message_text, show_menu


def _plain(label: str) -> str:
    """A label without its mnemonic, for the title bar."""
    return label.replace("&&", "\0").replace("&", "").replace("\0", "&")


class QuickComposerDialog(wx.Dialog):
    def __init__(self, label: str, i18n, before_close=None, spelling=None, mentions=None):
        super().__init__(None, title=_plain(label),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.DIALOG_NO_PARENT)
        self._before_close = before_close
        self._t = i18n.t
        self._checker, self._spelling_on = spelling or (None, None)
        self._mentions = mentions
        self._pending: list = []
        self._names: dict = {}
        self._everyone: set = set()
        self._suggestions: list = []
        self._mention_start = -1
        self._mention_query = ""
        self._joiner = SurrogateJoiner()
        sizer = wx.BoxSizer(wx.VERTICAL)
        # No mnemonic: the field is focused already, and the main window's
        # Alt letter could clash with Cancel's (Arabic: both on "ل").
        prompt = wx.StaticText(self)
        prompt.SetLabelText(_plain(label))
        sizer.Add(prompt, 0, wx.ALL, 8)
        # A single-line Windows edit drops everything after the first pasted break.
        self.field = wx.TextCtrl(
            self, style=wx.TE_MULTILINE | wx.TE_DONTWRAP | wx.TE_PROCESS_ENTER,
            size=(420, -1))
        sizer.Add(self.field, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self._mention_box = wx.BoxSizer(wx.VERTICAL)
        if mentions is not None:
            self._mention_label = wx.StaticText(self)
            self._mention_label.SetLabelText(_plain(i18n.t("mention_suggestions_label")))
            self._mention_list = wx.ListBox(self, style=wx.LB_SINGLE, size=(-1, 120))  # no type-ahead: typed characters go to the message field
            self._mention_box.Add(self._mention_label, 0, wx.LEFT | wx.TOP, 8)
            self._mention_box.Add(self._mention_list, 0, wx.EXPAND | wx.ALL, 8)
            self._mention_list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
            self._mention_list.Bind(wx.EVT_CHAR, self._on_list_char)
            self._mention_list.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self._pick())
        sizer.Add(self._mention_box, 0, wx.EXPAND)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        send = wx.Button(self, wx.ID_OK, i18n.t("send_message"))
        send.SetDefault()
        buttons.Add(send, 0, wx.RIGHT, 8)
        buttons.Add(wx.Button(self, wx.ID_CANCEL, i18n.t("cancel")))
        sizer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 8)
        self._sizer = sizer
        sizer.Hide(self._mention_box, recursive=True)
        self.SetSizerAndFit(sizer)
        self.SetEscapeId(wx.ID_CANCEL)

        self.field.Bind(wx.EVT_TEXT_PASTE, paste_message_text)
        self.field.Bind(wx.EVT_TEXT_ENTER, self._on_send)
        self.Bind(wx.EVT_BUTTON, self._on_send, id=wx.ID_OK)
        # Escape and the close box both end up here (SetEscapeId, wx's
        # OnCloseWindow emulating the Cancel button).
        self.Bind(wx.EVT_BUTTON, lambda event: self._close(wx.ID_CANCEL), id=wx.ID_CANCEL)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.field.Bind(wx.EVT_TEXT, self._on_text)
        self.field.Bind(wx.EVT_KEY_DOWN, self._on_key)
        if self._checker is not None:
            self.field.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        self.field.SetFocus()

    def _on_send(self, event):
        # Nothing typed: stay open rather than close on a stray Enter.
        if self.text():
            self._close(wx.ID_OK)

    def _close(self, answer: int):
        if self._before_close is not None:
            self._before_close()
        self.EndModal(answer)

    # ── Spelling ─────────────────────────────────────────────────────────────

    def _index(self, text: str, position: int) -> int:
        return caret_value_index(
            text, position, native_newline_width(text), platform_counts_utf16())

    def _on_text(self, event):
        text = self.field.GetValue()
        if self._checker is not None:
            if self._spelling_on():
                self._checker.text_changed(text)
            else:
                self._checker.reset(text)
        if self._mentions is not None:
            self._update_suggestions()
        event.Skip()

    def _on_char_hook(self, event):
        """Escape closes the open list before it closes the dialog; Enter in
        the list picks, rather than pressing the default Send button."""
        key = event.GetKeyCode()
        if self._mention_shown():
            if key == wx.WXK_ESCAPE:
                self._hide_suggestions()
                self.field.SetFocus()
                return
            if (key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
                    and wx.Window.FindFocus() is self._mention_list):
                self._pick()
                return
        event.Skip()

    def _on_key(self, event):
        key = event.GetKeyCode()
        if self._mention_shown():
            if key == wx.WXK_DOWN and self._mention_list.GetCount():
                self._mention_list.SetFocus()
                self._mention_list.SetSelection(0)
                return
        if self._checker is not None and key in CARET_KEYS:
            wx.CallAfter(self._cue_at_caret)
        event.Skip()

    # ── @mentions ────────────────────────────────────────────────────────────

    def _mention_shown(self) -> bool:
        return self._mentions is not None and self._sizer.IsShown(self._mention_box)

    def _show_suggestions(self, show: bool):
        if show == self._mention_shown():
            return
        self._sizer.Show(self._mention_box, show, recursive=True)
        self.Layout()
        self.Fit()

    def _hide_suggestions(self):
        self._show_suggestions(False)

    def _all_keyword(self) -> str:
        return self._t("mention_all_keyword")

    def _update_suggestions(self):
        """Rebuild the list for the @word at the caret, or hide it."""
        field = self.field
        text = field.GetValue()
        start, query = mention_query(
            text, self._index(text, field.GetInsertionPoint()))
        if start is None:
            self._hide_suggestions()
            return
        self._mention_start, self._mention_query = start, query
        matches = mention_matches(
            self._mentions.participants(), query, self._all_keyword(),
            self._mentions.normalize)
        self._suggestions = matches
        was_shown = self._mention_shown()
        if not matches:
            self._hide_suggestions()
            if was_shown:
                self._mentions.speak(self._t("mention_no_suggestions"))
            return
        self._mention_list.Freeze()
        try:
            self._mention_list.Clear()
            for name, jid in matches:
                self._mention_list.Append(
                    self._t("mention_all_label") if jid == ALL_JID else f"@{name}")
        finally:
            self._mention_list.Thaw()
        self._mention_list.SetSelection(0)
        self._show_suggestions(True)
        if not was_shown:
            self._mentions.speak(self._t("mention_suggestions_available"))

    def _pick(self):
        """Insert the selected suggestion in place of the @word."""
        index = self._mention_list.GetSelection()
        if not 0 <= index < len(self._suggestions):
            return
        name, jid = self._suggestions[index]
        field = self.field
        participants = self._mentions.participants()
        text, caret = insert_suggestion(
            field.GetValue(), self._mention_start, self._mention_query, name, jid,
            participants, self._all_keyword(), self._pending, self._names)
        if jid == ALL_JID:
            self._everyone |= {p for _, p in participants}
        field.ChangeValue(text)  # no EVT_TEXT: it would re-open the list
        field.SetInsertionPoint(native_position(
            text, caret, native_newline_width(text), platform_counts_utf16()))
        self._hide_suggestions()
        field.SetFocus()

    def _on_list_key(self, event):
        key = event.GetKeyCode()
        if key == wx.WXK_BACK:
            text = self.field.GetValue()
            edited = delete_before_caret(
                text, self.field.GetInsertionPoint(), native_newline_width(text),
                platform_counts_utf16())
            if edited is not None:
                self.field.SetFocus()
                self.field.ChangeValue(edited[0])
                self.field.SetInsertionPoint(edited[1])
                self._update_suggestions()
        else:
            event.Skip()  # Up and Down move the selection

    def _on_list_char(self, event):
        """A printable character typed in the list goes to the field."""
        unicode_key = typed_code(event)
        if unicode_key == wx.WXK_NONE or unicode_key < 32:
            event.Skip()
            return
        char = self._joiner.feed(unicode_key)  # an emoji can arrive in two halves
        if not char:
            return
        text = self.field.GetValue()
        value, caret = insert_at_caret(
            text, self.field.GetInsertionPoint(), char, native_newline_width(text),
            platform_counts_utf16())
        self.field.SetFocus()
        self.field.ChangeValue(value)
        self.field.SetInsertionPoint(caret)
        self._update_suggestions()

    def mentions(self):
        """``(pending jids, display names)`` of the mentions still written."""
        return prune_mentions(
            self.field.GetValue(), self._pending, self._names, self._everyone,
            self._all_keyword())

    def _cue_at_caret(self):
        if not self or not self._spelling_on():
            return  # closed meanwhile
        text = self.field.GetValue()
        self._checker.caret_moved(text, self._index(text, self.field.GetInsertionPoint()))

    def _on_context_menu(self, event):
        """The spelling suggestions for the word clicked or at the caret, then
        the edit commands; the field's own menu where there are none."""
        field = self.field
        text = field.GetValue()
        result = None
        if self._spelling_on():
            result = self._checker.suggestions_at(
                text, self._index(text, menu_position(field, event)))
        if result is None:
            event.Skip()
            return
        start, end, suggestions = result
        menu = wx.Menu()
        actions = {}
        spelling = wx.Menu()
        for suggestion in suggestions:
            item_id = wx.NewIdRef()
            spelling.Append(item_id, suggestion.replace("&", "&&"))
            actions[int(item_id)] = lambda s=suggestion: self._replace(start, end, s)
        menu.AppendSubMenu(spelling, self._t("spell_orthography"))
        menu.AppendSeparator()
        for command_id, label, enabled, action in edit_commands(field, self._t):
            menu.Append(command_id, label)
            menu.Enable(command_id, bool(enabled))
            actions[command_id] = action
        menu.Bind(wx.EVT_MENU, lambda e: actions.get(e.GetId(), e.Skip)())
        show_menu(field, event, menu)

    def _replace(self, start: int, end: int, replacement: str):
        """Replace GetValue() span [start, end) with *replacement*."""
        field = self.field
        text = field.GetValue()
        width = native_newline_width(text)
        utf16 = platform_counts_utf16()
        field.SetSelection(native_position(text, start, width, utf16),
                           native_position(text, end, width, utf16))
        field.WriteText(replacement)
        field.SetFocus()

    def text(self) -> str:
        return normalize_line_separators(self.field.GetValue()).strip()
