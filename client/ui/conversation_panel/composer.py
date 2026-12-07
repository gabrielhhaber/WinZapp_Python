"""ComposerMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

Moved verbatim out of ui/conversations.py. Methods run with ``self`` bound to
the ConversationsPanel instance, so every attribute set in
ConversationsPanel.__init__/init_UI is available here.
"""

import os
import tempfile
import threading
import wx
from ui.conversation_panel.channel_conversation import refuse_in_channel
from ui.shortcut_bindings import command_key_event
from ui.conversation_panel.call_capabilities import can_place_call, can_relocate_call_focus
from core.call_logic import MAX_GROUP_CALL_PARTICIPANTS, group_too_large_for_call
from ui.dialogs.emoji_picker import choose_and_insert_emoji
from core.text_surrogates import SurrogateJoiner
from core.caret_edit import delete_before_caret, insert_at_caret
from core.attachment_types import DEFAULT_PASTED_AUDIO_AS, pasted_attachment_media_type
from core.link_preview import (
    announce_link_previews_enabled,
    fetch_link_preview,
    find_first_url,
    link_preview_announcement,
)
from core.utils import (
    normalize_line_separators,
    to_editor_line_endings,
)
from core.emoticons import (
    caret_value_index,
    native_newline_width,
    native_position,
    platform_counts_utf16,
)
from core.spell_checker import (
    spell_check_active,
    windows_spellcheck_enabled,
)


def _value_index(text: str, position: int) -> int:
    """Native caret position -> index into GetValue() (UTF-16 aware)."""
    return caret_value_index(
        text, position, native_newline_width(text), platform_counts_utf16())


def message_field_style(settings) -> int:
    """Style of the message field. Without TE_DONTWRAP a long paragraph
    wraps, so Up/Down move (and a screen reader reads) by visual line rather
    than by whole paragraph; ``user_interface.message_field_wrap``, off by
    default."""
    style = wx.TE_MULTILINE | wx.TE_PROCESS_ENTER
    ui = (settings or {}).get("user_interface", {})
    if not (isinstance(ui, dict) and ui.get("message_field_wrap", False) is True):
        style |= wx.TE_DONTWRAP
    return style


# Keys that move the caret in the message field; each may land on a
# misspelled word.
_CARET_KEYS = frozenset((
    wx.WXK_LEFT, wx.WXK_RIGHT, wx.WXK_UP, wx.WXK_DOWN, wx.WXK_HOME,
    wx.WXK_END, wx.WXK_PAGEUP, wx.WXK_PAGEDOWN,
))


# Pressed on their own, these neither type nor delete anything, so they must
# not cancel the Backspace undo of an emoticon conversion — a screen reader
# user may press Shift or Control just to stop speech.
_MODIFIER_KEYS = frozenset((
    wx.WXK_SHIFT, wx.WXK_CONTROL, wx.WXK_ALT, wx.WXK_RAW_CONTROL,
    wx.WXK_WINDOWS_LEFT, wx.WXK_WINDOWS_RIGHT, wx.WXK_INSERT,
    wx.WXK_NUMPAD_INSERT, wx.WXK_CAPITAL,
))


class ComposerMixin:
    """The message composer: spell check, link preview, emoji picker,
    key/char/paste handling and the call buttons next to it.
    """

    def _spell_check_enabled(self) -> bool:
        """Whether spell checking runs in the message field.

        Three-valued, set in Settings > Geral (`spell_check_mode`): follow
        Windows' own spelling setting (Settings > Time & language > Typing >
        Spelling — the default), or override it in either direction. The
        whole decision lives in spell_check_active() (core/spell_checker.py),
        which is pure and therefore testable without a wx.App; this only
        supplies its two inputs.

        Read on every keystroke rather than cached at construction, so both
        sources of truth take effect immediately — no restart, and no need
        for the settings dialog to reach into this panel. The registry read
        behind windows_spellcheck_enabled() is memoised for a couple of
        seconds precisely because of that call rate.
        """
        try:
            general = self.main_window.settings.get("general", {})
        except Exception:
            return True
        return spell_check_active(general, windows_spellcheck_enabled())

    def _play_spelling_error_sound(self):
        """Play the currently configured spelling-error Sound Event."""
        self.main_window.spelling_error_sound.play()

    def _cue_spelling_at_caret(self, *_):
        """Play the error sound on arrival at a misspelled word."""
        spell_checker = getattr(self, "_spell_checker", None)
        if spell_checker is None or not self._spell_check_enabled():
            return
        text = self.message_field.GetValue()
        position = self.message_field.GetInsertionPoint()
        spell_checker.caret_moved(text, _value_index(text, position))

    def _cue_spelling_at_caret_on_click(self, event):
        event.Skip()
        wx.CallAfter(self._cue_spelling_at_caret)

    def _replace_spelling_word(self, start: int, end: int, replacement: str):
        """Replace GetValue() span [start, end) with *replacement*."""
        field = self.message_field
        text = field.GetValue()
        width = native_newline_width(text)
        utf16 = platform_counts_utf16()
        field.SetSelection(
            native_position(text, start, width, utf16),
            native_position(text, end, width, utf16),
        )
        field.WriteText(replacement)
        field.SetFocus()

    def _spelling_menu_position(self, event) -> int:
        """Native position the context menu was asked for.

        A right-click carries a screen point, which may be on another word
        than the caret; the Applications key carries none, so the caret is
        the target.
        """
        field = self.message_field
        screen = event.GetPosition()
        if screen != wx.DefaultPosition:
            try:
                result, position = field.HitTestPos(field.ScreenToClient(screen))
            except Exception:
                result = wx.TE_HT_UNKNOWN
            if result != wx.TE_HT_UNKNOWN:
                return position
        return field.GetInsertionPoint()

    def _on_message_field_context_menu(self, event):
        """Offer Windows spelling suggestions from Applications/right-click,
        and writing help on a non-empty draft."""
        checker = getattr(self, "_spell_checker", None)
        field = self.message_field
        text = field.GetValue()
        position = self._spelling_menu_position(event)
        result = None
        if checker is not None and self._spell_check_enabled():
            result = checker.suggestions_at(text, _value_index(text, position))
        writing_offered = self._writing_help_offered(text)
        quick_writing = self._writing_quick_actions(text) if hasattr(self, "_writing_quick_actions") else ()
        dictation_offered = self._dictation_menu_offered() if hasattr(self, "_dictation_menu_offered") else False
        if result is None and not writing_offered and not quick_writing and not dictation_offered:
            event.Skip()
            return
        t = self.main_window.i18n.t
        menu = wx.Menu()
        suggestion_ids = {}
        if result is not None:
            start, end, suggestions = result
            suggestions_menu = wx.Menu()
            for suggestion in suggestions:
                item_id = wx.NewIdRef()
                suggestions_menu.Append(item_id, suggestion.replace("&", "&&"))
                suggestion_ids[int(item_id)] = suggestion
            menu.AppendSubMenu(suggestions_menu, t("spell_orthography"))
            menu.AppendSeparator()
        if dictation_offered:
            dictate_item = menu.Append(wx.ID_ANY, self._dictation_menu_label())
            menu.Bind(wx.EVT_MENU, lambda e: self._on_dictation_shortcut(), dictate_item)
        if quick_writing:
            quick_menu = wx.Menu()
            for action, label_key in quick_writing:
                quick_item = quick_menu.Append(wx.ID_ANY, t(label_key))
                menu.Bind(
                    wx.EVT_MENU,
                    lambda e, a=action: self._on_writing_help(initial_action=a, auto_run=True),
                    quick_item,
                )
            menu.AppendSubMenu(quick_menu, t("writing_quick_menu"))
        if writing_offered:
            writing_item = menu.Append(wx.ID_ANY, self._writing_menu_label())
            menu.Bind(wx.EVT_MENU, lambda e: self._on_writing_help(), writing_item)
        if dictation_offered or quick_writing or writing_offered:
            menu.AppendSeparator()
        # Keep the standard edit commands next to the suggestions. The labels
        # come from the locale files: wx stock labels would be English, as the
        # client never creates a wx.Locale.
        edit_commands = (
            (wx.ID_UNDO, t("spell_menu_undo"), field.CanUndo(), field.Undo),
            (wx.ID_CUT, t("spell_menu_cut"), field.CanCut(), field.Cut),
            (wx.ID_COPY, t("spell_menu_copy"), field.CanCopy(), field.Copy),
            (wx.ID_PASTE, t("spell_menu_paste"), field.CanPaste(), field.Paste),
            (wx.ID_DELETE, t("spell_menu_delete"), field.CanCut(),
             lambda: field.Remove(*field.GetSelection())),
            (wx.ID_SELECTALL, t("spell_menu_select_all"), True, field.SelectAll),
        )
        edit_actions = {}
        for command_id, label, enabled, action in edit_commands:
            menu.Append(command_id, label)
            menu.Enable(command_id, bool(enabled))
            edit_actions[command_id] = action

        def on_menu(command_event):
            command_id = command_event.GetId()
            replacement = suggestion_ids.get(command_id)
            if replacement is not None:
                self._replace_spelling_word(start, end, replacement)
            elif command_id in edit_actions:
                edit_actions[command_id]()
            else:
                # Item-specific handlers must receive commands unknown here.
                command_event.Skip()

        menu.Bind(wx.EVT_MENU, on_menu)
        screen = event.GetPosition()
        if screen != wx.DefaultPosition:
            popup_at = field.ScreenToClient(screen)
        else:
            popup_at = field.PositionToCoords(field.GetInsertionPoint())
        try:
            if popup_at == wx.DefaultPosition:
                field.PopupMenu(menu)
            else:
                field.PopupMenu(menu, popup_at)
        finally:
            menu.Destroy()

    def on_change_message_field(self, event):
        if hasattr(self, "_sync_writing_help_button"):
            self._sync_writing_help_button()
        # Don't touch button visibility while recording or staging attachments.
        if self._is_recording or self._attachment_panel.IsShown():
            return
        msg = self.message_field.GetValue()
        # A conversation's draft put back (message_drafts.py): nobody typed it
        # just now, so no "typing..." for the contact and no spelling cue.
        restoring = getattr(self, "_restoring_draft", False)
        spell_checker = getattr(self, "_spell_checker", None)
        if spell_checker is not None:
            if self._spell_check_enabled() and not restoring:
                spell_checker.text_changed(msg)
            else:
                # Keep the checker's view of the field current while it is
                # switched off, so re-enabling it mid-message does not read
                # the whole existing text as one freshly typed word and fire
                # the cue for something the user typed minutes ago.
                spell_checker.reset(msg)
        if msg.strip():
            self.send_message_btn.Show()
            self.record_voice_message_btn.Hide()
            if hasattr(self, "_record_voice_system_btn"):
                self._record_voice_system_btn.Hide()
        else:
            self.send_message_btn.Hide()
            self.record_voice_message_btn.Show()
            if hasattr(self, "_record_voice_system_btn"):
                self._record_voice_system_btn.Show()
        if restoring:
            return
        # Typed (or cleared by a send): keep the persisted draft current
        # (draft_persistence.py); without this nothing is saved until the
        # conversation is left.
        note_draft = getattr(self, "_note_draft_changed", None)
        if callable(note_draft):
            note_draft(msg)
        # Sync typing status with WPPConnect (only on state transitions)
        if self.conversation is not None:
            jid = self.conversation.get("remoteJid", "")
            if jid and not jid.endswith("@newsletter"):
                is_group = jid.endswith("@g.us")
                now_typing = bool(msg.strip())
                if now_typing != self._is_typing:
                    self._is_typing = now_typing
                    self.main_window.send_typing_status(jid, now_typing, is_group)
                elif now_typing:
                    # Keeps "typing" alive (or brings it back after it went
                    # idle): official apps repeat it while keys keep arriving.
                    note = getattr(self.main_window, "note_typing_activity", None)
                    if callable(note):
                        note(jid, is_group)
        self._on_text_changed_mention_check()
        self._schedule_link_preview_check()

    # ── Outgoing link preview (see core/link_preview.py) ────────────────────

    _LINK_PREVIEW_DEBOUNCE_MS = 700

    def _schedule_link_preview_check(self):
        """Debounce URL detection: re-checked shortly after typing pauses,
        not on every keystroke — a preview fetch is a real HTTP request."""
        if (getattr(self, "conversation", None) or {}).get("remoteJid", "").endswith("@newsletter"):
            return      # a channel update carries no link card (sending.py)
        if self._link_preview_debounce_timer is not None:
            self._link_preview_debounce_timer.Stop()
        self._link_preview_debounce_timer = wx.CallLater(
            self._LINK_PREVIEW_DEBOUNCE_MS, self._check_link_preview_for_current_text
        )

    def _check_link_preview_for_current_text(self):
        url = find_first_url(self.message_field.GetValue())

        if url != self._link_preview_source_url and (
            self._pending_link_preview is not None or self._link_preview_source_url
        ):
            self._clear_link_preview()

        if not url or url == self._link_preview_dismissed_url:
            return
        if self._link_preview_source_url == url:
            # Already asked for this exact URL: resolved, still loading, or
            # failed. Typing on around the link must not fetch it again, or
            # every pause would repeat "Loading link preview..." and the
            # failure reason. Changing or removing the URL clears this.
            return

        self._link_preview_fetch_token += 1
        token = self._link_preview_fetch_token
        self._link_preview_source_url = url

        self._announce_link_preview("loading")

        def _bg_fetch():
            failure = {}
            preview = fetch_link_preview(
                url, report=lambda reason, status=0: failure.update(
                    reason=reason, status=status))
            wx.CallAfter(self._on_link_preview_fetched, token, url, preview, failure)

        threading.Thread(target=_bg_fetch, daemon=True).start()

    def _announce_link_preview(self, kind, failure=None):
        """Say what is happening to the link preview (loading, added or why it
        failed), unless Settings > Spoken content turned these off."""
        main_window = getattr(self, "main_window", None)
        if main_window is None or not announce_link_previews_enabled(main_window.settings):
            return
        failure = failure or {}
        main_window.output(link_preview_announcement(
            main_window.i18n, kind, failure.get("reason", ""), failure.get("status", 0)))

    def _on_link_preview_fetched(self, token, url, preview, failure=None):
        # Superseded by a later fetch, or by the field being cleared, while
        # this one was still in flight on its own thread.
        if token != self._link_preview_fetch_token:
            return
        if find_first_url(self.message_field.GetValue()) != url:
            return
        if not preview:
            # No title/description available, or the page could not be read.
            self._announce_link_preview("failed", failure)
            return
        self._pending_link_preview = preview
        self._announce_link_preview("added")
        self._remove_link_preview_btn.Show()
        self.conversation_panel.Layout()

    def _on_remove_link_preview(self, event=None):
        """User explicitly dismissed the preview — stays dismissed for this
        exact URL until the field's URL actually changes to something else
        (mirrors WhatsApp Web's own composer: closing the card doesn't bring
        it right back while you keep typing around the same link)."""
        self._link_preview_dismissed_url = self._link_preview_source_url
        self._clear_link_preview()
        wx.CallAfter(self.message_field.SetFocus)

    def _clear_link_preview(self):
        self._link_preview_fetch_token += 1  # invalidate any in-flight fetch
        self._pending_link_preview = None
        self._link_preview_source_url = ""
        if self._remove_link_preview_btn.IsShown():
            self._remove_link_preview_btn.Hide()
            self.conversation_panel.Layout()

    def _on_open_emoji_picker(self, event):
        """Insert an emoji at the caret without leaving the message editor."""
        if (
            self.conversation is None
            or not self.conversation_panel.IsShown()
            or not self.message_field.IsShown()
            or not self.message_field.IsEnabled()
            or not self.message_field.IsEditable()
        ):
            return
        choose_and_insert_emoji(self, self.message_field, self.main_window.i18n)

    def _on_conversation_char_hook(self, event):
        if self._is_phantom_nvda_char(event):
            # Veto here too, not just in _on_message_field_char(): this hook
            # runs for the whole panel regardless of which child control
            # currently has focus, and the "type anywhere to reply" redirect
            # below treats 'ÿ' as an ordinary alnum character — chr(0xFF)
            # .isalnum() is True in Python — so with focus on the
            # conversations/messages list (the common case while browsing
            # with a screen reader) it was moving focus to message_field and
            # writing 'ÿ' into it via WriteText(), bypassing that other
            # veto entirely, since WriteText() never raises EVT_CHAR.
            return  # consume — do not insert, do not Skip()
        kc = event.GetKeyCode()
        # Intercept Esc and Enter when the mention suggestion list has focus so
        # they are handled here, before the accelerator table fires
        # close_conversation for Esc or any other panel-level binding.
        if hasattr(self, "_mention_panel") and self._mention_panel.IsShown():
            event = command_key_event(self, 'autocomplete', event)
            kc = event.GetKeyCode()
            if kc == wx.WXK_ESCAPE:
                self._hide_mention_suggestions()
                wx.CallAfter(self.message_field.SetFocus)
                return  # do NOT Skip — blocks the Esc → close_conversation accelerator
            if wx.Window.FindFocus() is self._mention_list and kc in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
                idx = self._mention_list.GetSelection()
                if 0 <= idx < len(self._mention_suggestions):
                    name, jid = self._mention_suggestions[idx]
                    self._insert_mention(name, jid)
                return  # do NOT Skip
            if kc == -1:
                event.Skip()
                return
        if not self._should_redirect_char_to_message(event):
            event.Skip()
            return

        char = self._typed_char(event)
        if not char:
            event.Skip()
            return
        self.message_field.SetFocus()
        self.message_field.WriteText(char)

    @staticmethod
    def _typed_char(event) -> str:
        """What the key of this EVT_CHAR_HOOK types (core/typed_key.py): the
        hook's GetUnicodeKey() is a virtual key code for anything but A-Z and
        0-9, and "/" on an ABNT2 keyboard came out as "Á"."""
        from core.typed_key import ascii_letter_or_digit, typed_char
        shift = event.ShiftDown()
        caps = bool(wx.GetKeyState(wx.WXK_CAPITAL))
        raw = getattr(event, "GetRawKeyCode", None)
        flags = getattr(event, "GetRawKeyFlags", None)
        typed = None
        if callable(raw):
            typed = typed_char(raw(), (flags() >> 16) & 0xFF if callable(flags) else 0,
                               shift, caps)
        if typed is None:
            typed = ascii_letter_or_digit(event.GetUnicodeKey(), shift, caps)
        return typed

    def _should_redirect_char_to_message(self, event) -> bool:
        if self.conversation is None or not self.conversation_panel.IsShown():
            return False
        if not self.message_field.IsShown() or not self.message_field.IsEnabled():
            return False
        if self._is_recording:
            return False
        if event.ControlDown() or event.AltDown():
            return False
        if hasattr(event, "MetaDown") and event.MetaDown():
            return False

        key = event.GetUnicodeKey()
        if key == wx.WXK_NONE:
            return False
        if self._is_phantom_nvda_char(event):
            # chr(0xFF).isalnum() is True in Python, so the alnum check
            # below would otherwise wave this straight through — see
            # _is_phantom_nvda_char()'s docstring.
            return False
        # Only redirect a letter or a digit, as the keyboard layout types it —
        # never Delete, Backspace, punctuation or a function key.
        typed = self._typed_char(event)
        if not typed or not typed.isalnum():
            return False

        focus = wx.Window.FindFocus()
        if focus is self.message_field or isinstance(focus, wx.TextCtrl):
            return False

        return True

    def _sync_voice_call_button(self, jid: str):
        self._update_call_start_buttons(jid)
        # Discovery is independent of the size limit for starting a call.
        self._watch_group_calls(str(jid or ""))
        self.conversation_panel.Layout()
        self.Layout()

    def _update_call_start_buttons(self, jid: str):
        jid = str(jid or "")
        is_self_chat = bool(jid) and self.main_window._is_self_jid(jid)
        # Groups are callable too: WhatsApp Web's group-info buttons start the
        # same native group call WinZapp asks the Node patch for. Newsletters,
        # broadcast lists and the self-chat have no call to place.
        unavailable = jid.endswith(("@newsletter", "@broadcast")) or is_self_chat
        too_large = (
            jid.endswith("@g.us") and getattr(self, "_group_call_blocked_jid", "") == jid
        )
        callable_chat = bool(jid) and not unavailable
        is_group = jid.endswith("@g.us")
        voice_supported = can_place_call(self.main_window, is_group=is_group)
        video_supported = can_place_call(self.main_window, is_video=True, is_group=is_group)
        # The buttons give way to "Join" / "Return to call" while a call of
        # this chat goes on (group_calls.py). They come back when it ends:
        # the chat's watch asks again, and the end of this device's call
        # re-syncs them (MainWindow._sync_voice_call_bar).
        existing = bool(self._chat_call_kind(jid))
        hidden_focus = changed = False
        for button, shown in (
            (self._voice_call_btn, callable_chat and voice_supported and not too_large and not existing),
            (self._video_call_btn, callable_chat and video_supported and not too_large and not existing),
            (self._group_call_unavailable_btn, callable_chat and voice_supported and too_large and not existing),
        ):
            if button.IsShown() == shown:
                continue
            hidden_focus |= not shown and button.HasFocus()
            button.Show(shown)
            changed = True
        if hidden_focus and can_relocate_call_focus(self):
            target = self._group_call_join_btn if self._group_call_join_btn.IsShown() else self.message_field
            target.SetFocus()
        return changed

    def _set_group_call_limit(self, jid: str, participant_count: int):
        """Main-thread callback: swap the call buttons for the "cannot call"
        link button when the open group is over the WhatsApp call limit."""
        if not self.conversation or self.conversation.get("remoteJid") != jid:
            return
        self._group_call_blocked_jid = (
            jid if group_too_large_for_call(participant_count) else ""
        )
        self._sync_voice_call_button(jid)

    def _group_call_refused(self, jid: str) -> bool:
        """Say why a call cannot start in a group over the limit (the shortcuts
        reach the call handlers even though the buttons are hidden)."""
        if not jid.endswith("@g.us") or getattr(self, "_group_call_blocked_jid", "") != jid:
            return False
        i18n = self.main_window.i18n
        self.main_window.output(
            i18n.t("group_call_unavailable_note").format(limit=MAX_GROUP_CALL_PARTICIPANTS),
            interrupt=True,
        )
        return True

    def _on_voice_call(self, _event=None):
        if not self.conversation:
            return
        jid = str(self.conversation.get("remoteJid") or "")
        if self._chat_call_kind(jid):
            self._on_join_ongoing_group_call()
            return
        if self._group_call_refused(jid):
            return
        name = self.conversation_name or self.conversation.get("name") or ""
        self.main_window.start_voice_call(jid, name)

    def _on_video_call(self, _event=None):
        if not self.conversation:
            return
        jid = str(self.conversation.get("remoteJid") or "")
        if self._chat_call_kind(jid):
            self._on_join_ongoing_group_call()
            return
        if self._group_call_refused(jid):
            return
        name = self.conversation_name or self.conversation.get("name") or ""
        self.main_window.start_video_call(jid, name)

    def _on_message_field_key_down(self, event):
        """↓ moves focus to the mention list when suggestions are visible.
        Shift+Enter inserts a newline instead of sending — TE_PROCESS_ENTER
        makes plain Enter fire EVT_TEXT_ENTER (send) on this control, and
        wx's native multiline edit control only inserts a literal newline on
        Ctrl+Enter, with no Shift+Enter equivalent of its own (issue #16)."""
        from ui.shortcut_bindings import matches
        from core.keyboard_shortcuts import SECTION
        kc = event.GetKeyCode()
        if kc == wx.WXK_BACK:
            if self._undo_emoticon_conversion():
                return  # consume — the undo replaced the emoji and boundary
        elif kc not in _MODIFIER_KEYS:
            # Undo is for the keystroke right after a conversion only.
            self._emoticon_undo = None
        if kc == wx.WXK_DOWN and self._mention_panel.IsShown():
            if self._mention_list.GetCount() > 0:
                self._mention_list.SetFocus()
                self._mention_list.SetSelection(0)
            return  # consume — don't let the field handle ↓
        preferences = getattr(getattr(self, 'main_window', None), 'settings', {}).get(SECTION, {})
        if 'composer.send' in preferences and matches(self, event, 'composer.send'):
            self.on_send_message(event)
            return
        if matches(self, event, 'composer.newline'):
            # WriteText() inserts at the control's own insertion point (and
            # over any active selection) and lets the native control manage
            # the caret itself — necessary because on Windows a multiline
            # wx.TextCtrl stores line breaks internally as \r\n while
            # GetInsertionPoint()/SetInsertionPoint() count positions in that
            # native representation, not the \n-only positions GetValue()
            # reports. The previous approach (rebuild the whole value with a
            # plain "\n", then SetInsertionPoint(pos + 1)) assumed one
            # inserted character, but Windows silently expands it to two —
            # so the caret landed one character short, between the \r and
            # the \n. NVDA then kept announcing everything typed next as
            # still on the previous line (issue #48).
            # WriteText() raises no EVT_CHAR, so the newline ends an
            # emoticon here rather than in _on_message_field_char().
            self._convert_emoticon_before_caret("\n")
            self.message_field.WriteText("\n")
            self.on_change_message_field(None)
            return  # consume — don't send and don't double-insert
        if (kc in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
                and 'composer.send' in preferences):
            # The old Enter gesture must not still reach EVT_TEXT_ENTER/send.
            from ui.shortcut_bindings import pass_to_ancestor_command
            if pass_to_ancestor_command(self, event):
                return
            self.message_field.WriteText('\n')
            self.on_change_message_field(None)
            return
        if kc in _CARET_KEYS:
            # The caret has not moved yet; check once the control has.
            wx.CallAfter(self._cue_spelling_at_caret)
        event.Skip()

    @staticmethod
    def _is_phantom_nvda_char(event) -> bool:
        """True for the bogus U+00FF character that a screen reader's own
        modifier-key gestures (Windows+NVDA+Left/Right and others — issue
        #71 — and reportedly Alt+Tab as well) leak into whatever control is
        focused, or into the message field via the "type anywhere to reply"
        redirect below when it isn't (see _on_conversation_char_hook()).

        Reported live: each press of Windows+NVDA+Left/Right inserted one
        literal 'ÿ' into the message field, even though no text key was
        pressed and the same gestures type nothing in other applications.
        NVDA's own keyboard hook is supposed to swallow these combinations
        entirely; when the OS still emits a WM_CHAR for one anyway (observed
        specifically for Windows-key gestures NVDA intercepts), it carries
        the character U+00FF — not a value any real keyboard layout produces
        by pressing the Windows key plus an arrow. That makes it safe to
        veto unconditionally rather than trying to special-case NVDA's own
        modifier state, which wx never sees. Checked at every entry point
        that can put a character into the message field — see
        _on_conversation_char_hook() for the other one.

        The character comes from a key no keyboard has: VK 0xFF, which
        NVDA (and Windows itself) injects so that releasing the Windows key
        after a gesture does not open the Start menu. An injected key has no
        scan code; a real "ÿ" (a dead "¨" then "y", or a layout that has the
        letter) comes from a physical key with one. So only 0xFF *without* a
        scan code is vetoed: the old check refused every "ÿ", and nobody
        could type one in the message field. In the conversation's char hook
        the phantom never gets as far as this either: the layout types
        nothing for VK 0xFF (core/typed_key.py), where GetUnicodeKey() was
        taken for the character. An event with no raw flags (no way to
        tell) keeps the old veto.
        """
        if event.GetUnicodeKey() != 0xFF:
            return False
        flags = getattr(event, "GetRawKeyFlags", None)
        if not callable(flags):
            return True
        return (flags() >> 16) & 0xFF == 0

    def _on_message_field_char(self, event):
        if self._is_phantom_nvda_char(event):
            return  # veto — do not insert, do not Skip()
        key = event.GetUnicodeKey()
        if key != wx.WXK_NONE:
            # Before Skip(): the native control inserts the character after
            # this returns, so it lands after the emoji.
            self._convert_emoticon_before_caret(chr(key))
        event.Skip()

    def _on_text_field_paste(self, event):
        """Intercept pastes: non-text clipboard content becomes an
        attachment (see _paste_clipboard_as_attachment()); otherwise, Unicode
        line/paragraph separators become \n.

        Bound to every field here whose text ends up on WhatsApp — the
        message field and the attachment caption — and works off the control
        that raised the event, so adding another one is a single Bind().

        Rich clipboard sources — Google Docs, Word, websites, Apple apps —
        put U+2028 LINE SEPARATOR / U+2029 PARAGRAPH SEPARATOR where a plain
        editor stores \n. A wx.TextCtrl keeps them verbatim: the native
        control does not render them as breaks (a paste looks like a single
        long line), yet WhatsApp renders U+2029 as a paragraph break on the
        receiving side. The result is the "it looks fine here but arrives
        with weird breaks" report. Normalizing the pasted text here makes the
        field, the screen reader and the recipient all agree.
        """
        if not wx.TheClipboard.Open():
            event.Skip()
            return
        try:
            if self._paste_clipboard_as_attachment():
                return
            if not wx.TheClipboard.IsSupported(wx.DataFormat(wx.DF_UNICODETEXT)):
                event.Skip()
                return
            data = wx.TextDataObject()
            if not wx.TheClipboard.GetData(data):
                event.Skip()
                return
            text = data.GetText()
        finally:
            wx.TheClipboard.Close()
        target = event.GetEventObject()
        normalized = normalize_line_separators(text)
        # Multiline only: a screen reader needs CRLF to navigate the pasted
        # block line by line, and the send path collapses it back to a bare
        # newline before anything reaches WhatsApp. The caption field shares
        # this handler and is multiline too; a single-line control would just
        # hold the control characters. See to_editor_line_endings().
        if normalized and getattr(target, "IsMultiLine", None) and target.IsMultiLine():
            normalized = to_editor_line_endings(normalized)
        if normalized != text and target is not None:
            # WriteText() replaces the current selection and fires EVT_TEXT,
            # keeping the mention check / send-button logic in sync.
            target.WriteText(normalized)
            return  # consume — the native paste must not run on top of this
        event.Skip()

    def _paste_from_messages_list(self) -> bool:
        """Paste clipboard content while the message history has focus.

        File/image clipboard formats keep their attachment semantics; text is
        inserted into the composer at its current caret position. This avoids
        Windows exposing a copied Explorer file as a text path and makes Ctrl+V
        behave consistently whether focus is in the history or the composer.
        """
        if self.conversation is None:
            return False

        if not wx.TheClipboard.Open():
            self.message_field.SetFocus()
            return True

        text = None
        try:
            if self._paste_clipboard_as_attachment():
                return True
            if wx.TheClipboard.IsSupported(wx.DataFormat(wx.DF_UNICODETEXT)):
                data = wx.TextDataObject()
                if wx.TheClipboard.GetData(data):
                    # message_field is multiline; same reasoning as
                    # _on_text_field_paste().
                    text = to_editor_line_endings(data.GetText())
        finally:
            wx.TheClipboard.Close()

        self.message_field.SetFocus()
        if text is not None:
            self.message_field.WriteText(text)
        return True

    def _paste_clipboard_as_attachment(self) -> bool:
        """Ctrl+V of non-text clipboard content (files copied in Explorer, or
        an image copied from a browser/screenshot tool) attaches it directly
        — same shortcut the official WhatsApp client offers — instead of
        doing nothing useful in a plain wx.TextCtrl. Files skip the picker
        dialog entirely and land straight in the attachment panel with the
        caption field focused, exactly like choosing them there would.

        Must be called with the clipboard already open (the caller,
        _on_text_field_paste, holds it for its own checks too — nested
        wx.TheClipboard.Open() calls fail). Returns True when it staged
        something, so the caller must not also run the native/text paste.
        """
        if self.conversation is None:
            return False

        if wx.TheClipboard.IsSupported(wx.DataFormat(wx.DF_FILENAME)):
            if refuse_in_channel(self, "photo_video"):
                return True       # consumed: refused, and said why
            # (a pasted document or audio is refused when the batch is sent:
            # refuse_attachments_in_channel())
            data = wx.FileDataObject()
            if wx.TheClipboard.GetData(data):
                paths = [p for p in data.GetFilenames() if os.path.isfile(p)]
                if paths:
                    # An audio file goes out as audio or as a document by the
                    # user's choice (Settings > Files and saving), so the row
                    # shown while sending already has the type WhatsApp will
                    # show — not one a later refresh corrects.
                    pasted_audio_as = self.main_window.settings.get(
                        "general", {}).get("pasted_audio_as", DEFAULT_PASTED_AUDIO_AS)
                    for path in paths:
                        self._staged_attachments.append(
                            {
                                "path": path,
                                "media_type": pasted_attachment_media_type(
                                    path, pasted_audio_as),
                            }
                        )
                    self._show_attachment_panel()
                    return True

        if wx.TheClipboard.IsSupported(wx.DataFormat(wx.DF_BITMAP)):
            if refuse_in_channel(self, "photo_video"):
                return True       # consumed: refused, and said why
            data = wx.BitmapDataObject()
            if wx.TheClipboard.GetData(data):
                bitmap = data.GetBitmap()
                if bitmap.IsOk():
                    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
                    tmp.close()
                    if bitmap.SaveFile(tmp.name, wx.BITMAP_TYPE_PNG):
                        self._staged_attachments.append(
                            {"path": tmp.name, "media_type": "image"}
                        )
                        self._show_attachment_panel()
                        return True

        return False

    def _on_mention_list_key_down(self, event):
        """Keyboard navigation inside the mention suggestion list."""
        event = command_key_event(self, 'autocomplete', event)
        kc = event.GetKeyCode()

        if kc in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            idx = self._mention_list.GetSelection()
            if 0 <= idx < len(self._mention_suggestions):
                name, jid = self._mention_suggestions[idx]
                self._insert_mention(name, jid)
            return

        if kc == wx.WXK_ESCAPE:
            self._hide_mention_suggestions()
            self.message_field.SetFocus()
            return

        if kc == wx.WXK_BACK:
            # Backspace: remove the character before the caret (a whole emoji,
            # never half of one: core/caret_edit.py) and update the filter
            text = self.message_field.GetValue()
            edited = delete_before_caret(text, self.message_field.GetInsertionPoint(),
                                         native_newline_width(text), platform_counts_utf16())
            if edited is not None:
                self.message_field.ChangeValue(edited[0])
                self.message_field.SetInsertionPoint(edited[1])
                wx.CallAfter(self._on_mention_list_after_char)
            return

        # ↑ / ↓ — let ListBox move the selection naturally; NVDA reads it
        event.Skip()

    def _on_mention_list_char(self, event):
        """Printable chars typed in the list are redirected to the message field."""
        uc = event.GetUnicodeKey()
        if uc == wx.WXK_NONE or uc < 32:
            event.Skip()
            return
        # An emoji arrives as two events, one per UTF-16 half; inserting each
        # half on its own left loose surrogates that a later slice split and
        # the send could not encode (core/text_surrogates.py).
        joiner = self.__dict__.setdefault("_mention_char_joiner", SurrogateJoiner())
        ch = joiner.feed(uc)
        if not ch:
            return
        text = self.message_field.GetValue()
        # By native caret units: an emoji takes two on Windows, and a caret
        # moved by one would sit between its halves (core/caret_edit.py)
        value, caret = insert_at_caret(text, self.message_field.GetInsertionPoint(), ch,
                                       native_newline_width(text), platform_counts_utf16())
        self.message_field.ChangeValue(value)
        self.message_field.SetInsertionPoint(caret)
        wx.CallAfter(self._on_mention_list_after_char)

    def _on_mention_list_after_char(self):
        """Update mention suggestions after a char was injected from the list."""
        i18n = self.main_window.i18n
        start, query = self._get_mention_query()
        if start is None:
            self._hide_mention_suggestions()
            self.main_window.output(i18n.t("mention_no_suggestions"), interrupt=True)
            self.message_field.SetFocus()
            return
        self._mention_query = query
        self._update_mention_suggestions(query)
        # Return focus to the list so the user can keep typing or navigate
        if self._mention_suggestions:
            self._mention_list.SetFocus()
            self._mention_list.SetSelection(0)

    def _on_mention_list_selected_mouse(self, event):
        """Mouse click or double click on mention list item inserts it."""
        idx = self._mention_list.GetSelection()
        if 0 <= idx < len(self._mention_suggestions):
            name, jid = self._mention_suggestions[idx]
            self._insert_mention(name, jid)
