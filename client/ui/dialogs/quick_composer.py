"""The virtual buffer's quick composer: a one-line message for the open chat.

Opened by the virtual buffer's Send message / Reply keys from another program
(main_window/virtual_buffer_compose.py), so it has no parent window: the main
window may be hidden in the tray. Enter sends, Escape closes; the caller does
the sending. The focus goes back to the program in use through *before_close*,
called while the dialog is still in front: once it hides as the active window,
Windows hands the activation to WinZapp's main window instead.

Spelling works as in the message field when *spelling* is given, a
(checker, enabled) pair: the error sound on a misspelled word typed or
reached with the caret keys, and its suggestions from the Applications key.
"""

import wx

from core.emoticons import (
    caret_value_index, native_newline_width, native_position, platform_counts_utf16,
)
from core.utils import normalize_line_separators
from ui.field_editing import CARET_KEYS, edit_commands


def _plain(label: str) -> str:
    """A label without its mnemonic, for the title bar."""
    return label.replace("&&", "\0").replace("&", "").replace("\0", "&")


class QuickComposerDialog(wx.Dialog):
    def __init__(self, label: str, i18n, before_close=None, spelling=None):
        super().__init__(None, title=_plain(label),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.DIALOG_NO_PARENT)
        self._before_close = before_close
        self._t = i18n.t
        self._checker, self._spelling_on = spelling or (None, None)
        sizer = wx.BoxSizer(wx.VERTICAL)
        # No mnemonic: the field is focused already, and the main window's
        # Alt letter could clash with Cancel's (Arabic: both on "ل").
        prompt = wx.StaticText(self)
        prompt.SetLabelText(_plain(label))
        sizer.Add(prompt, 0, wx.ALL, 8)
        self.field = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER, size=(420, -1))
        sizer.Add(self.field, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        send = wx.Button(self, wx.ID_OK, i18n.t("send_message"))
        send.SetDefault()
        buttons.Add(send, 0, wx.RIGHT, 8)
        buttons.Add(wx.Button(self, wx.ID_CANCEL, i18n.t("cancel")))
        sizer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 8)
        self.SetSizerAndFit(sizer)
        self.SetEscapeId(wx.ID_CANCEL)

        self.field.Bind(wx.EVT_TEXT_ENTER, self._on_send)
        self.Bind(wx.EVT_BUTTON, self._on_send, id=wx.ID_OK)
        # Escape and the close box both end up here (SetEscapeId, wx's
        # OnCloseWindow emulating the Cancel button).
        self.Bind(wx.EVT_BUTTON, lambda event: self._close(wx.ID_CANCEL), id=wx.ID_CANCEL)
        if self._checker is not None:
            self.field.Bind(wx.EVT_TEXT, self._on_text)
            self.field.Bind(wx.EVT_KEY_DOWN, self._on_key)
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
        if self._spelling_on():
            self._checker.text_changed(text)
        else:
            self._checker.reset(text)
        event.Skip()

    def _on_key(self, event):
        if event.GetKeyCode() in CARET_KEYS:
            wx.CallAfter(self._cue_at_caret)
        event.Skip()

    def _cue_at_caret(self):
        if not self or not self._spelling_on():
            return  # closed meanwhile
        text = self.field.GetValue()
        self._checker.caret_moved(text, self._index(text, self.field.GetInsertionPoint()))

    def _on_context_menu(self, event):
        """The spelling suggestions for the word at the caret, then the edit
        commands; the field's own menu where there are none."""
        field = self.field
        text = field.GetValue()
        result = None
        if self._spelling_on():
            result = self._checker.suggestions_at(
                text, self._index(text, field.GetInsertionPoint()))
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
        at = field.PositionToCoords(field.GetInsertionPoint())
        if at == wx.DefaultPosition:
            field.PopupMenu(menu)
        else:
            field.PopupMenu(menu, at)
        menu.Destroy()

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
