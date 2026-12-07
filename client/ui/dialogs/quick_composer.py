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

Group @mention suggestions work as in the main composer when *mentions* is
given (``MentionSource``): typing ``@`` offers matching participants and
``@all``/``@todos``, ``Down`` moves into the list, ``Enter`` inserts the
chosen mention and ``Escape`` closes only the suggestions while leaving the
dialog open.
"""

from typing import Callable, NamedTuple
import wx

from core.caret_edit import delete_before_caret, insert_at_caret
from core.emoticons import (
    caret_value_index, native_newline_width, native_position, platform_counts_utf16,
)
from core.mention_suggestions import (
    active_mentions_in_text, apply_mention_insertion, filter_mention_suggestions,
    mention_query_at,
)
from core.text_surrogates import SurrogateJoiner
from core.utils import normalize_line_separators
from ui.field_editing import CARET_KEYS, edit_commands, menu_position, show_menu
from ui.shortcut_bindings import command_key_event


def _plain(label: str) -> str:
    """A label without its mnemonic, for the title bar."""
    return label.replace("&&", "\0").replace("&", "").replace("\0", "&")


class MentionSource(NamedTuple):
    """Group participants, JID normalization and speech gate for quick @mentions."""
    participants: Callable[[], list]
    fetch_if_empty: Callable[[], None]
    normalize_jid: Callable[[str], str]
    speak: Callable[..., None]
    main_window: object = None
    subscribe: Callable[[Callable[[], None] | None], None] | None = None


class QuickComposerDialog(wx.Dialog):
    def __init__(self, label: str, i18n, before_close=None, spelling=None, mentions=None):
        super().__init__(None, title=_plain(label),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.DIALOG_NO_PARENT)
        self._before_close = before_close
        self._t = i18n.t
        self._checker, self._spelling_on = spelling or (None, None)
        self._mentions = mentions
        self._main_window = mentions.main_window if mentions is not None else None
        self._mention_panel = None
        self._mention_list = None
        self._mention_suggestions = []
        self._mention_active = False
        self._mention_start_pos = -1
        self._mention_query = ""
        self._pending_mentions = []
        self._pending_mention_display_names = {}
        self._all_mentioned_jids = set()

        sizer = wx.BoxSizer(wx.VERTICAL)
        # No mnemonic: the field is focused already, and the main window's
        # Alt letter could clash with Cancel's (Arabic: both on "ل").
        prompt = wx.StaticText(self)
        prompt.SetLabelText(_plain(label))
        sizer.Add(prompt, 0, wx.ALL, 8)
        self.field = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER, size=(420, -1))
        sizer.Add(self.field, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        if mentions is not None:
            self._mention_panel = wx.Panel(self)
            mention_sizer = wx.BoxSizer(wx.VERTICAL)
            mention_sizer.Add(
                wx.StaticText(self._mention_panel, label=i18n.t("mention_suggestions_label")),
                0, wx.LEFT | wx.TOP, 3,
            )
            self._mention_list = wx.ListBox(
                self._mention_panel, style=wx.LB_SINGLE, size=(-1, 120),
            )
            self._mention_list.Bind(wx.EVT_KEY_DOWN, self._on_mention_list_key_down)
            self._mention_list.Bind(wx.EVT_CHAR, self._on_mention_list_char)
            self._mention_list.Bind(wx.EVT_LISTBOX_DCLICK, self._on_mention_list_selected_mouse)
            mention_sizer.Add(self._mention_list, 0, wx.EXPAND | wx.ALL, 3)
            self._mention_panel.SetSizer(mention_sizer)
            self._mention_panel.Hide()
            sizer.Add(self._mention_panel, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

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
        if self._checker is not None or self._mentions is not None:
            self.field.Bind(wx.EVT_TEXT, self._on_text)
            self.field.Bind(wx.EVT_KEY_DOWN, self._on_key)
        if self._checker is not None:
            self.field.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        if self._mentions is not None:
            self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
            if self._mentions.subscribe is not None:
                self._mentions.subscribe(self._refresh_mention_suggestions)
        self.field.SetFocus()

    def _on_send(self, event):
        # Nothing typed: stay open rather than close on a stray Enter.
        if self.text():
            self._close(wx.ID_OK)

    def _close(self, answer: int):
        mentions = getattr(self, "_mentions", None)
        if mentions is not None and mentions.subscribe is not None:
            mentions.subscribe(None)
        if self._before_close is not None:
            self._before_close()
        self.EndModal(answer)

    # ── Spelling ─────────────────────────────────────────────────────────────

    def _index(self, text: str, position: int) -> int:
        return caret_value_index(
            text, position, native_newline_width(text), platform_counts_utf16())

    def _on_text(self, event):
        text = self.field.GetValue()
        checker = getattr(self, "_checker", None)
        if checker is not None:
            if self._spelling_on():
                checker.text_changed(text)
            else:
                checker.reset(text)
        if getattr(self, "_mentions", None) is not None:
            self._check_mentions()
        event.Skip()

    def _on_key(self, event):
        kc = event.GetKeyCode()
        panel = getattr(self, "_mention_panel", None)
        if kc == wx.WXK_DOWN and panel is not None and panel.IsShown():
            if self._mention_list.GetCount() > 0:
                self._mention_list.SetFocus()
                self._mention_list.SetSelection(0)
            return
        if getattr(self, "_checker", None) is not None and kc in CARET_KEYS:
            wx.CallAfter(self._cue_at_caret)
        event.Skip()

    def _cue_at_caret(self):
        if not self or self._checker is None or not self._spelling_on():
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

    # ── @mentions ────────────────────────────────────────────────────────────

    def _mention_panel_shown(self) -> bool:
        panel = getattr(self, "_mention_panel", None)
        return panel is not None and panel.IsShown()

    def _focus_is_list(self) -> bool:
        if self._mention_list is None:
            return False
        try:
            return wx.Window.FindFocus() is self._mention_list
        except wx.PyNoAppError:
            return False

    def _on_char_hook(self, event):
        """Intercept autocomplete Escape/Enter before dialog default/escape handling."""
        if self._mention_panel_shown():
            in_list = self._focus_is_list()
            mapped = command_key_event(self, "autocomplete", event)
            kc = mapped.GetKeyCode()
            if kc == wx.WXK_ESCAPE:
                if in_list:
                    self.field.SetFocus()
                self._hide_mention_suggestions()
                return
            if in_list and kc in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
                self._insert_selected_mention()
                return
            if in_list and kc == -1:
                # An autocomplete shortcut freed Enter; keep it out of Send.
                mapped.Skip()
                return
        event.Skip()

    def _get_mention_query(self):
        text = self.field.GetValue()
        index = self._index(text, self.field.GetInsertionPoint())
        return mention_query_at(text, index)

    def _check_mentions(self):
        start, query = self._get_mention_query()
        if start is None:
            self._hide_mention_suggestions()
            return
        if not self._mentions.participants():
            self._mentions.fetch_if_empty()
        self._mention_active = True
        self._mention_start_pos = start
        self._mention_query = query
        self._update_mention_suggestions(query)

    def _refresh_mention_suggestions(self):
        if not self or not self._mention_active:
            return
        self._update_mention_suggestions(self._mention_query, announce=False)

    def _update_mention_suggestions(self, query: str, *, announce: bool = True):
        matches = filter_mention_suggestions(
            self._mentions.participants(),
            query,
            self._t("mention_all_keyword"),
            normalize_jid=self._mentions.normalize_jid,
        )
        self._mention_suggestions = matches
        was_visible = self._mention_panel_shown()
        if not matches:
            self._hide_mention_suggestions(clear_active=False)
            if was_visible and announce:
                self._mentions.speak(self._t("mention_no_suggestions"), interrupt=True)
            return

        self._mention_list.Freeze()
        try:
            self._mention_list.Clear()
            all_label = self._t("mention_all_label")
            for name, jid in matches:
                self._mention_list.Append(all_label if jid == "@all" else f"@{name}")
        finally:
            self._mention_list.Thaw()

        if not was_visible:
            self._mention_panel.Show()
            self._mention_panel.Layout()
            self.Layout()
            self.Fit()
        self._mention_list.SetSelection(0)
        if announce and not was_visible:
            self._mentions.speak(self._t("mention_suggestions_available"), interrupt=False)

    def _hide_mention_suggestions(self, *, clear_active: bool = True):
        if clear_active:
            self._mention_active = False
        if self._mention_panel_shown():
            if self._focus_is_list():
                self.field.SetFocus()
            self._mention_panel.Hide()
            self.Layout()
            self.Fit()

    def _insert_selected_mention(self):
        idx = self._mention_list.GetSelection()
        if 0 <= idx < len(self._mention_suggestions):
            name, jid = self._mention_suggestions[idx]
            self._insert_mention(name, jid)

    def _insert_mention(self, display_name: str, jid: str):
        start = self._mention_start_pos
        if start < 0:
            return
        text = self.field.GetValue()
        new_text, new_caret, added = apply_mention_insertion(
            text, start, self._mention_query, display_name, jid,
            self._mentions.participants(), self._t("mention_all_keyword"),
        )
        for p_jid, p_name in added:
            if p_jid not in self._pending_mentions:
                self._pending_mentions.append(p_jid)
            if p_jid not in self._pending_mention_display_names or jid != "@all":
                self._pending_mention_display_names[p_jid] = p_name
            if jid == "@all":
                self._all_mentioned_jids.add(p_jid)

        self.field.ChangeValue(new_text)
        self.field.SetInsertionPoint(native_position(
            new_text, new_caret,
            native_newline_width(new_text), platform_counts_utf16(),
        ))
        if getattr(self, "_checker", None) is not None:
            self._checker.reset(new_text)
        # Move focus off the list before hiding its panel so Windows does not
        # bounce focus to the default Send button.
        self.field.SetFocus()
        self._hide_mention_suggestions()

    def _on_mention_list_key_down(self, event):
        mapped = command_key_event(self, "autocomplete", event)
        kc = mapped.GetKeyCode()
        if kc in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._insert_selected_mention()
            return
        if kc == wx.WXK_ESCAPE:
            self.field.SetFocus()
            self._hide_mention_suggestions()
            return
        if kc == wx.WXK_BACK:
            text = self.field.GetValue()
            edited = delete_before_caret(
                text, self.field.GetInsertionPoint(),
                native_newline_width(text), platform_counts_utf16(),
            )
            if edited is not None:
                self.field.ChangeValue(edited[0])
                self.field.SetInsertionPoint(edited[1])
                if getattr(self, "_checker", None) is not None:
                    self._checker.reset(edited[0])
                wx.CallAfter(self._on_mention_list_after_char)
            return
        mapped.Skip()

    def _on_mention_list_char(self, event):
        uc = event.GetUnicodeKey()
        if uc == wx.WXK_NONE or uc < 32:
            event.Skip()
            return
        joiner = self.__dict__.setdefault("_mention_char_joiner", SurrogateJoiner())
        ch = joiner.feed(uc)
        if not ch:
            return
        text = self.field.GetValue()
        value, caret = insert_at_caret(
            text, self.field.GetInsertionPoint(), ch,
            native_newline_width(text), platform_counts_utf16(),
        )
        self.field.ChangeValue(value)
        self.field.SetInsertionPoint(caret)
        if getattr(self, "_checker", None) is not None:
            self._checker.reset(value)
        wx.CallAfter(self._on_mention_list_after_char)

    def _on_mention_list_after_char(self):
        if not self:
            return
        start, query = self._get_mention_query()
        if start is None:
            self.field.SetFocus()
            self._hide_mention_suggestions()
            self._mentions.speak(self._t("mention_no_suggestions"), interrupt=True)
            return
        self._mention_start_pos = start
        self._mention_query = query
        self._update_mention_suggestions(query)
        if self._mention_suggestions:
            self._mention_list.SetFocus()
            self._mention_list.SetSelection(0)
        else:
            self.field.SetFocus()

    def _on_mention_list_selected_mouse(self, event):
        self._insert_selected_mention()

    def text(self) -> str:
        return normalize_line_separators(self.field.GetValue()).strip()

    def mentions(self) -> tuple[list[str], dict[str, str]]:
        """Pending ``(jids, {jid: display_name})`` still referenced in ``text()``."""
        if getattr(self, "_mentions", None) is None or not self._pending_mentions:
            return [], {}
        return active_mentions_in_text(
            self.text(),
            self._pending_mentions,
            self._pending_mention_display_names,
            all_keyword=self._t("mention_all_keyword"),
            all_jids=self._all_mentioned_jids,
        )
