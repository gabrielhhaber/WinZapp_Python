"""VirtualBufferMixin — part of MainWindow (see main_window/__init__.py).

The virtual buffer (issue #1037): system-wide keys that walk WinZapp's lists
while another program keeps the focus. Settings > Accessibility turns it on;
until then not one of its keys is registered with Windows. Every key starts
unbound and is set in Settings > Keyboard shortcuts.

Up to two buffers:

* Accounts: the running accounts with the virtual buffer on, shown only when
  there are two or more (``virtual_buffer_accounts.py``, which also passes
  the keys from one account's process to another's);
* Messages: the open chat's message list, a mirror of the list on screen.

Previous / Next chat walk the main chat list (rows as shown, search and
filter applied) from any buffer and say the chat's row, as arrowing through
the list would. With WinZapp's window in front the chat opens there and then,
the way choosing it in the list does (the open-chat focus setting included).
From another program it is only *chosen*: the Messages buffer opens it, and so
marks it read, when a key first acts on its messages, and bringing the window
back opens it the normal way, even when the buffer already did.

The list's own focused row is the cursor. A key moves the list (focus
and selection, never the keyboard focus) and says the row, so the window and
the buffer can never disagree, and a live update that keeps the list's place
keeps the buffer's too. The order of the buffers, the cursor and the speech
come from ``core/virtual_buffer.py``.
"""

import functools
import logging

import wx

from core import virtual_buffer as vb
from core import virtual_buffer_compose as vbc
from core.accessible_speech import own_process_has_foreground
from core.call_logic import call_hotkey_setting
from core.conversation_view import MAIN
from core.hotkey_sync import release_hotkey_managers, sync_hotkey_managers
from main_window.win32_helpers import _HotkeyManager
from ui.accessible import CompatListBoxMessagesCtrl, MockListEvent

_AVAILABLE = ("messages",)


class VirtualBufferMixin:
    # ── Setting and keys ─────────────────────────────────────────────────────

    def _virtual_buffer_enabled(self) -> bool:
        accessibility = getattr(self, "settings", {}).get("accessibility", {})
        return bool(accessibility.get("virtual_buffer_enabled", False))

    def _wanted_virtual_buffer_hotkeys(self) -> dict:
        """action -> ((vk, mod), callback): nothing while the buffer is off,
        or while another account holds the keys."""
        if not self._virtual_buffer_holds_keys():
            return {}
        return self._virtual_buffer_bound_keys()

    def _virtual_buffer_bound_keys(self, wait=True) -> dict:
        """The keys set in Settings, while the buffer is on (*wait*: see
        _virtual_buffer_install_keys)."""
        if getattr(self, "_shutting_down", False) or not self._virtual_buffer_enabled():
            return {}
        general = self._virtual_buffer_key_settings(wait=wait)
        wanted = {}
        for action in vb.ACTIONS:
            key = call_hotkey_setting(general, vb.hotkey_setting_key(action))
            if key:
                wanted[action] = (key, functools.partial(self._on_virtual_buffer_key, action))
        return wanted

    def _sync_virtual_buffer_hotkeys(self):
        """Hold exactly the keys the setting and Settings > Keyboard shortcuts ask for."""
        let_go = self._virtual_buffer_settle_keys()
        managers = getattr(self, "_virtual_buffer_hotkey_managers", None)
        if managers is None:
            managers = self._virtual_buffer_hotkey_managers = {}
        sync_hotkey_managers(
            managers, self._wanted_virtual_buffer_hotkeys(),
            lambda key, callback: _HotkeyManager(key[0], key[1], callback),
            "virtual_buffer")
        if let_go:
            # Only once this process's registrations are gone.
            self._virtual_buffer_offer_keys_in_background()

    def _release_virtual_buffer_hotkeys(self):
        release_hotkey_managers(
            getattr(self, "_virtual_buffer_hotkey_managers", None) or {}, "virtual_buffer",
            wait=True)  # another account registers them straight after
        self._virtual_buffer_pass_keys_on_exit()

    def _on_virtual_buffer_key(self, action: str):
        if (getattr(self, "_shutting_down", False) or not self._virtual_buffer_enabled()
                # a press queued before a handoff: the other account answers now
                or not self._virtual_buffer_holds_keys()):
            return
        # Native hotkeys arrive via CallAfter, bypassing the wx interaction filter.
        getattr(self, "_away_interaction", lambda: None)()
        self._virtual_buffer_answering = True
        try:
            self._virtual_buffer_refresh_accounts()
            if vb.opens_chosen_chat(action, self._virtual_buffer_active_id()):
                self._virtual_buffer_open_chosen_chat()
            if action in ("previous_buffer", "next_buffer"):
                self._virtual_buffer_switch(-1 if action == "previous_buffer" else 1)
            elif action in vb.CHAT_ACTIONS:
                self._virtual_buffer_chat_step(action)
            elif action in vb.ITEM_ACTIONS:
                self._virtual_buffer_step(action)
            elif action in vb.MOVE_ACTIONS:
                self._virtual_buffer_move(action)
            elif action in vb.COMPOSE_ACTIONS:
                self._virtual_buffer_compose(action)
            elif action in vb.VOICE_ACTIONS:
                self._virtual_buffer_voice(action)
            elif action == "open_link":
                self._virtual_buffer_open_link()
            elif action == "cycle_speech_mode":
                self._virtual_buffer_cycle_speech_mode()
        except Exception:
            logging.exception("[virtual_buffer] the %s key failed", action)
        finally:
            self._virtual_buffer_answering = False

    # ── Buffers ──────────────────────────────────────────────────────────────

    def _virtual_buffer_order(self) -> list:
        accessibility = getattr(self, "settings", {}).get("accessibility", {})
        available = _AVAILABLE
        if getattr(self, "_virtual_buffer_account_items", None):
            available = _AVAILABLE + ("accounts",)
        return vb.visible_order(accessibility.get("virtual_buffer_order"), available)

    def _virtual_buffer_active_id(self) -> str:
        visible = self._virtual_buffer_order()
        active = getattr(self, "_virtual_buffer_active", None)
        if active not in visible:
            active = self._virtual_buffer_active = vb.switch_buffer(visible, None, 0)
        return active

    def _virtual_buffer_list(self, buffer_id):
        if buffer_id == "accounts":
            return self._virtual_buffer_accounts_cursor()
        panel = self.conversations_panel
        if buffer_id == "chats":
            return panel.conversations_list
        return panel.messages_list

    def _virtual_buffer_item_rows(self, buffer_id) -> list:
        """The rows of the list that are items: a chat each, or a message (or
        the unread separator); never the "no chats"/"no messages" row."""
        if buffer_id == "accounts":
            return list(range(len(self._virtual_buffer_account_items)))
        panel = self.conversations_panel
        lst = self._virtual_buffer_list(buffer_id)
        if buffer_id == "chats":
            return list(range(min(len(panel.chats_list), lst.GetItemCount())))
        if panel.conversation is None:
            return []
        rows = panel._sorted_messages[:lst.GetItemCount()]
        return [i for i, msg in enumerate(rows)
                if not (isinstance(msg, dict) and msg.get("_type") == "empty_placeholder")]

    def _virtual_buffer_item_text(self, buffer_id, row) -> str:
        """What the row says on screen. A message is rendered again because
        the classic list cuts a row's text at 511 characters."""
        if row is None or row < 0:
            return ""
        if buffer_id == "accounts":
            items = self._virtual_buffer_account_items
            return items[row][1] if row < len(items) else ""
        panel = self.conversations_panel
        if buffer_id == "chats":
            return self._virtual_buffer_list("chats").GetItemText(row, 0)
        messages = panel._sorted_messages
        if row >= len(messages):
            return ""
        return panel._render_message_line(messages[row], index=row, total=len(messages))

    def _virtual_buffer_go_to(self, buffer_id, row):
        """Put the list's cursor on *row*, as an arrow key would, without
        taking the keyboard focus from wherever it is."""
        lst = self._virtual_buffer_list(buffer_id)
        lst.Focus(row)
        # The classic list's own focus handler loads a history page when the
        # first message is reached (as Home does), moving it down a few rows.
        row = lst.GetFocusedItem()
        lst.Select(row, True)
        lst.EnsureVisible(row)
        if buffer_id == "messages" and isinstance(lst, CompatListBoxMessagesCtrl):
            # A native list box reports no change made from code; the
            # message list's own handlers are what a user's arrow key reaches.
            panel = self.conversations_panel
            panel.on_message_selected(MockListEvent(row))
            panel._on_message_focused(MockListEvent(row))

    def _virtual_buffer_cursor(self, buffer_id):
        """(item rows, the row the cursor is on as an item)."""
        rows = self._virtual_buffer_item_rows(buffer_id)
        focused = self._virtual_buffer_list(buffer_id).GetFocusedItem()
        return rows, vb.current_row(rows, focused)

    def _virtual_buffer_quiet(self, buffer_id) -> bool:
        """The keyboard is already in the mirrored list: the screen reader
        reads the row itself, and saying it again would double it."""
        try:
            return (own_process_has_foreground()
                    and wx.Window.FindFocus() is self._virtual_buffer_list(buffer_id))
        except Exception:
            return False

    def _virtual_buffer_speak(self, text: str):
        if text:
            self.speak_output.output(text, interrupt=True, even_in_background=True)

    # ── Keys ─────────────────────────────────────────────────────────────────

    def _virtual_buffer_switch(self, delta: int):
        visible = self._virtual_buffer_order()
        active = self._virtual_buffer_active_id()
        target = vb.switch_buffer(visible, active, delta)
        if target is None:
            return
        if active == "accounts" and target != "accounts" and self._virtual_buffer_hand_off(target):
            return  # the account under the Accounts cursor answers
        self._virtual_buffer_active = target
        self._virtual_buffer_enter(target)

    def _virtual_buffer_enter(self, target: str, prefix: str = ""):
        """Land on *target* and say "<buffer>, N items" and its current item,
        after *prefix* (the account's name when the keys just came here)."""
        if target == "messages":
            self._virtual_buffer_open_chosen_chat()
        rows, row = self._virtual_buffer_cursor(target)
        lst = self._virtual_buffer_list(target)
        if row is not None and lst.GetFocusedItem() not in rows:
            self._virtual_buffer_go_to(target, row)
        self._virtual_buffer_speak(vb.join_speech(prefix, vb.switch_announcement(
            target, len(rows), self._virtual_buffer_item_text(target, row), self.i18n.t)))

    def _virtual_buffer_chat_step(self, action: str):
        """Previous / Next chat: move the chat list's cursor and say the row.
        With the window in front the chat opens now; from another program it
        is chosen, opened by the next key on its messages
        (_virtual_buffer_open_chosen_chat) and again when the window comes
        back (_virtual_buffer_came_forward). From Accounts with the cursor
        on another account, the keys go to it first, as leaving Accounts
        for Messages does: its chats are the ones the user is on."""
        if (self._virtual_buffer_active_id() == "accounts"
                and self._virtual_buffer_hand_off("messages")):
            return  # that account says its name and its Messages buffer
        panel = self.conversations_panel
        lst = panel.conversations_list
        rows = self._virtual_buffer_item_rows("chats")
        focused = lst.GetFocusedItem()
        if focused not in rows:
            # No chat row focused in the list: step from the open chat's.
            open_jid = (panel.conversation or {}).get("remoteJid")
            focused = next((i for i in rows if open_jid
                            and panel.chats_list[i].get("remoteJid") == open_jid), focused)
        row, edge = vb.step_row(rows, focused, vb.CHAT_ACTIONS[action])
        self._virtual_buffer_active = "messages"
        if edge == "empty":
            self._virtual_buffer_speak(vb.buffer_summary("chats", 0, self.i18n.t))
            return
        moved = row != lst.GetFocusedItem()
        if moved:
            self._virtual_buffer_go_to("chats", row)
        row = lst.GetFocusedItem()
        jid = panel.chats_list[row].get("remoteJid")
        in_front = self._virtual_buffer_window_in_front()
        # With the chat open now: one opened in the window since drops it.
        self._virtual_buffer_chosen_chat = (jid, (panel.conversation or {}).get("remoteJid"))
        # Reached from another program: opened again when the window returns.
        self._virtual_buffer_return_chat = None if in_front else jid
        self._virtual_buffer_speak(vb.item_announcement(
            edge, self._virtual_buffer_item_text("chats", row), self.i18n.t))
        if in_front:
            self._virtual_buffer_open_chosen_chat(take_focus=True)

    def _virtual_buffer_window_in_front(self) -> bool:
        """WinZapp's main window is the active one (not one of its dialogs).
        The foreground is asked too: Windows+D leaves the window's own flag
        saying active while the desktop has the keys."""
        return (bool(getattr(self, "_main_window_active", False))
                and not getattr(self, "_window_hidden", False)
                and own_process_has_foreground())

    def _virtual_buffer_open_chosen_chat(self, take_focus=False):
        """Open the chat Previous / Next chat chose, the way choosing it in
        the list does (and so mark it read). *take_focus*: as the list's
        Enter does, the open-chat focus setting applies, and a chat already
        open is opened again; without it, focus is left alone."""
        chosen = getattr(self, "_virtual_buffer_chosen_chat", None)
        if not chosen:
            return
        panel = self.conversations_panel
        # A recording or an open composer belongs to the open chat: later.
        if (getattr(self, "_virtual_buffer_dialog", None) is not None
                or vbc.voice_state(panel).recording):
            return
        self._virtual_buffer_chosen_chat = None
        jid, open_then = chosen
        open_now = (panel.conversation or {}).get("remoteJid")
        if open_now != open_then or (open_now == jid and not take_focus):
            return
        self._virtual_buffer_open_chat(jid, take_focus)

    def _virtual_buffer_open_chat(self, jid, take_focus):
        panel = self.conversations_panel
        chat = next((c for c in panel.chats_list if c.get("remoteJid") == jid), None)
        if chat is None:  # it left the list (archived, deleted)
            return
        if take_focus and not (panel.IsShown() and panel.conversations_list.IsShown()):
            # Status, Calls, the archived or locked list is on screen: back
            # to the chats first, as Alt+1 does, or focus lands out of sight.
            self.lock_chat_vault(silent=True, show_conversations=False)
            panel.show_chat_panel(MAIN, focus=False)
        panel.navigate_to_conversation(chat, origin=MAIN, take_focus=take_focus)

    def _virtual_buffer_forget_chat_keys(self):
        """Something else opens a chat (a notification, a link): what the chat
        keys chose must not open over it."""
        self._virtual_buffer_chosen_chat = None
        self._virtual_buffer_return_chat = None

    def _virtual_buffer_came_forward(self):
        """The main window became the active one: a chat Previous / Next chat
        reached from another program opens the normal way, open-chat focus
        setting included, even when the Messages buffer already opened it."""
        if getattr(self, "_virtual_buffer_return_chat", None):
            wx.CallAfter(self._virtual_buffer_open_returned_chat)

    def _virtual_buffer_open_returned_chat(self):
        jid = getattr(self, "_virtual_buffer_return_chat", None)
        if not jid or getattr(self, "_shutting_down", False):
            return
        panel = self.conversations_panel
        call_bar = getattr(self, "incoming_call_bar", None)
        if not self._virtual_buffer_window_in_front():
            return  # a dialog came forward: on the next return
        self._virtual_buffer_return_chat = None
        if (vbc.voice_state(panel).recording  # it belongs to the open chat
                or (call_bar is not None and call_bar.IsShown())):
            # Dropped, not deferred: a later return, after the user moved
            # on (the call, the locked chats), must not pull them away.
            return
        if getattr(self, "_virtual_buffer_chosen_chat", None):
            self._virtual_buffer_open_chosen_chat(take_focus=True)
        elif (panel.conversation or {}).get("remoteJid") == jid:
            # The buffer opened it; anything opened since (a toast) wins.
            self._virtual_buffer_open_chat(jid, take_focus=True)

    def _virtual_buffer_step(self, action: str):
        buffer_id = self._virtual_buffer_active_id()
        lst = self._virtual_buffer_list(buffer_id)
        rows = self._virtual_buffer_item_rows(buffer_id)
        row, edge = vb.step_row(rows, lst.GetFocusedItem(), action)
        if edge == "top" and buffer_id == "messages":
            if action == "previous_item":
                row, edge = self._virtual_buffer_older_messages(row)
            elif self._virtual_buffer_older_history_step() != "top":
                edge = None  # older messages exist: not the top of the chat
        moved = row is not None and row != lst.GetFocusedItem()
        if moved:
            self._virtual_buffer_go_to(buffer_id, row)
        if edge == "empty":
            text = vb.buffer_summary(buffer_id, 0, self.i18n.t)
        elif edge == "loading":
            text = self.i18n.t("virtual_buffer_loading")
        else:
            # Read back from the list: a history page loaded on the way moves
            # every row down, and the message stays the one focused.
            text = vb.item_announcement(
                edge, self._virtual_buffer_item_text(buffer_id, lst.GetFocusedItem()),
                self.i18n.t,
                # Unmoved, the screen reader has nothing to read: say the item.
                quiet=moved and self._virtual_buffer_quiet(buffer_id))
        self._virtual_buffer_speak(text)

    def _virtual_buffer_older_history_step(self) -> str:
        panel = self.conversations_panel
        jid = (panel.conversation or {}).get("remoteJid", "")
        return vb.older_history_step(
            bool(panel._is_loading_more),
            jid in (getattr(panel, "_reached_server_start", None) or {}),
            panel._messages_offset)

    def _virtual_buffer_older_messages(self, first_row):
        """Previous item on the first loaded message: load older ones as Home
        in the list does, and say Top only at the real beginning."""
        panel = self.conversations_panel
        step = self._virtual_buffer_older_history_step()
        if step == "top":
            return first_row, "top"
        if step == "loading":
            return None, "loading"
        before = len(panel._sorted_messages)
        if panel._messages_offset > 0:
            panel._load_more_messages()
        else:
            panel._load_older_messages()
        if len(panel._sorted_messages) > before:
            rows, here = self._virtual_buffer_cursor("messages")
            return vb.step_row(rows, here, "previous_item")
        if panel._is_loading_more:
            return None, "loading"
        return first_row, "top"

    def _virtual_buffer_move(self, action: str):
        accessibility = self.settings.setdefault("accessibility", {})
        active = self._virtual_buffer_active_id()
        order, result = vb.move_buffer(
            accessibility.get("virtual_buffer_order"), self._virtual_buffer_order(),
            active, action)
        if result and result[0] == "moved":
            accessibility["virtual_buffer_order"] = order
            self._schedule_save_settings(delay=0.5)
        self._virtual_buffer_speak(vb.move_announcement(active, result, self.i18n.t))
