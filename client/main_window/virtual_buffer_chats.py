"""VirtualBufferChatsMixin — part of MainWindow (see main_window/__init__.py).

The virtual buffer's Previous / Next chat keys (issue #1214), which replace
the old Chats buffer. They move the main chat list's own cursor and say the
row as the list shows it (unread count included), or what Settings >
Accessibility > Virtual buffer chat announcements chooses, without wrapping.

* WinZapp in front: the key opens the chat at once, as choosing it in the
  list does (the open-chat focus setting applies, it is marked read, and a
  chat already open is opened again).
* WinZapp in the background: the key only *chooses* the chat. It opens, and is
  marked read, on the first key that acts on its messages (``open_pending``).
  Coming back to the window opens it again the normal way, open-chat focus
  setting included, even when that key already opened it
  (``open_on_activation``). Until it opens, the chosen chat sounds and reads
  as the open one (``_is_open_conversation``) and the chat left open behind it
  counts as another chat (``_virtual_buffer_open_chat_in_view``), but only in
  the account holding the keys.
* From the Accounts buffer with the cursor on another account, a chat key
  hands the keys to that account first, as leaving Accounts for Messages does.

The pure rules live in ``core/virtual_buffer_chats.py``.
"""

import logging

import wx

from core import virtual_buffer_chats as vbch
from core import virtual_buffer_compose as vbc
from core.accessible_speech import own_process_has_foreground
from core.conversation_view import MAIN
from main_window.vb_chat_text import custom_chat_text


class VirtualBufferChatsMixin:
    # The chat chosen with the chat keys while WinZapp was in the background
    # and not opened yet (its JID), or None.
    _virtual_buffer_pending_jid = None
    # The chat the chat keys chose in the background, opened again (focus
    # setting included) when the window comes back, or None. Unlike the
    # pending one it outlives the buffer's own quiet open of that chat.
    _virtual_buffer_return_jid = None

    # ── Chosen, not opened ───────────────────────────────────────────────────

    def _virtual_buffer_chat_for(self, jid):
        """The chat list's entry for *jid*, or None."""
        if not jid:
            return None
        return next((c for c in self.conversations_panel.chats_list
                     if vbch.same_chat(c.get("remoteJid", ""), jid, self._normalize_jid)), None)

    def _virtual_buffer_chosen_chat(self):
        """The chat the chat keys chose in the background (open or not), or
        None; one that left the list is forgotten."""
        jid = self._virtual_buffer_pending_jid
        if not jid:
            return None
        chat = self._virtual_buffer_chat_for(jid)
        if chat is None:
            self._virtual_buffer_pending_jid = None
        return chat

    def _virtual_buffer_pending_chat(self):
        """The chosen chat that is not the open one yet, or None. None too
        while the keys are with another account: the user is on its chats,
        so this one's open chat is the current one again."""
        if not getattr(self, "_virtual_buffer_holds_keys", lambda: True)():
            return None
        chat = self._virtual_buffer_chosen_chat()
        if chat is None:
            return None
        open_jid = (self.conversations_panel.conversation or {}).get("remoteJid", "")
        if vbch.same_chat(open_jid, chat.get("remoteJid", ""), self._normalize_jid):
            return None
        return chat

    def _virtual_buffer_forget_pending(self):
        """The user opened a chat some other way (or a notification was
        clicked): whatever the keys had chosen no longer applies."""
        self._virtual_buffer_pending_jid = None
        self._virtual_buffer_return_jid = None

    def _virtual_buffer_is_pending(self, remote_jid: str) -> bool:
        """Whether *remote_jid* is the chosen chat that is not open yet."""
        if not getattr(self, "_virtual_buffer_holds_keys", lambda: True)():
            return False
        pending = self._virtual_buffer_pending_jid
        return bool(pending) and vbch.same_chat(pending, remote_jid, self._normalize_jid)

    def _virtual_buffer_open_chat_in_view(self) -> bool:
        """False while another chat is chosen and waiting to open: the chat
        left open behind it is not the one being read, so a message in it is
        not marked read and its unread count goes up."""
        return self._virtual_buffer_pending_chat() is None

    def _virtual_buffer_open_pending(self):
        """Open the chosen chat the way choosing it in the list does (so it is
        read), keyboard focus left alone. Nothing when none is waiting. Coming
        back to the window still opens it the normal way."""
        chat = self._virtual_buffer_pending_chat()
        self._virtual_buffer_pending_jid = None
        if chat is None:
            return
        return_jid = self._virtual_buffer_return_jid
        self.conversations_panel.navigate_to_conversation(chat, origin=MAIN, take_focus=False)
        # navigate_to_conversation forgets the choice: this open is the
        # buffer's own, not another one overtaking it.
        self._virtual_buffer_return_jid = return_jid

    # ── The keys ─────────────────────────────────────────────────────────────

    def _virtual_buffer_window_in_front(self) -> bool:
        try:
            return bool(
                own_process_has_foreground()
                and not getattr(self, "_window_hidden", False)
                and self.IsShown() and not self.IsIconized() and self.IsActive())
        except Exception:
            return False

    def _virtual_buffer_chat_step(self, action: str):
        if (self._virtual_buffer_active_id() == "accounts"
                and self._virtual_buffer_hand_off("messages")):
            return  # that account says its name and its Messages buffer
        panel = self.conversations_panel
        lst = panel.conversations_list
        rows = list(range(min(len(panel.chats_list), lst.GetItemCount())))
        row, edge = vbch.step_chat(rows, lst.GetFocusedItem(), action)
        if row is not None and row != lst.GetFocusedItem():
            self._virtual_buffer_go_to_chat(row)
        text = vbch.chat_announcement(edge, self._virtual_buffer_chat_text(row), self.i18n.t)
        if row is not None:
            if self._virtual_buffer_window_in_front():
                self._virtual_buffer_forget_pending()
                panel.navigate_to_conversation(panel.chats_list[row], origin=MAIN, take_focus=True)
            else:
                jid = panel.chats_list[row].get("remoteJid") or None
                self._virtual_buffer_pending_jid = self._virtual_buffer_return_jid = jid
        self._virtual_buffer_speak(text)

    def _virtual_buffer_chat_text(self, row) -> str:
        """The chat as Settings > Accessibility asks it to be said: the list
        row, or the custom announcement (``vb_chat_text.py``)."""
        if row is None:
            return ""
        panel = self.conversations_panel
        custom = custom_chat_text(self, panel, row)
        return custom if custom is not None else panel.conversations_list.GetItemText(row, 0)

    def _virtual_buffer_go_to_chat(self, row: int):
        """The chat list's cursor on *row*, as an arrow key would put it,
        without taking the keyboard focus from where it is."""
        lst = self.conversations_panel.conversations_list
        lst.Focus(row)
        row = lst.GetFocusedItem()
        lst.Select(row, True)
        lst.EnsureVisible(row)

    # ── Coming back to the window ────────────────────────────────────────────

    def _virtual_buffer_activation_blocker(self):
        panel = self.conversations_panel
        call_bar = getattr(self, "incoming_call_bar", None)
        try:
            dialog_open = any(
                isinstance(w, wx.Dialog) and w.IsShown() for w in wx.GetTopLevelWindows())
            ringing = call_bar is not None and bool(call_bar.IsShown())
        except Exception:
            dialog_open, ringing = False, False
        return vbch.activation_blocker(
            vbc.voice_state(panel).recording, dialog_open, ringing)

    def _virtual_buffer_open_on_activation(self):
        """The window came back after the chat keys were used from another
        program: open the chosen chat as choosing it in the list does (focus
        setting included), even when it is already open, the Messages buffer
        having opened it. A dialog in front keeps it waiting; a recording or
        a ringing call drops it."""
        jid = self._virtual_buffer_return_jid
        if not jid:
            return
        try:
            blocker = self._virtual_buffer_activation_blocker()
            if blocker and vbch.activation_waits(blocker):
                return
            self._virtual_buffer_forget_pending()
            chat = None if blocker else self._virtual_buffer_chat_for(jid)
            if chat is not None:
                self.conversations_panel.navigate_to_conversation(
                    chat, origin=MAIN, take_focus=True)
            elif not blocker:
                # The chat left the list while hidden: restore_window() left
                # focus to this open, so land it as a plain restore would.
                self._focus_after_restore()
        except Exception:
            logging.exception("[virtual_buffer] opening the chosen chat on activation failed")
