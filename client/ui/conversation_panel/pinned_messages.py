"""Pinned-message overview, visit-scoped reads and explicit history navigation."""

import logging
import wx

from ui.optional_button import OptionalButton
from core.conversation_view import conversation_in_view


def announce_pinned_count(settings) -> bool:
    """Settings > Spoken content: say how many messages are pinned when a
    chat opens (on by default, issue #848)."""
    return bool((settings or {}).get("speech_content", {}).get("announce_pinned_messages", True))


class PinnedMessagesMixin:
    def _init_pinned_messages_button(self, sizer):
        self._pinned_messages = []
        self._pinned_visit = None
        self._pinned_request = None
        self._pinned_snapshot_known = False
        self._pinned_writes = set()
        self._pinned_deferred_read = {}
        self._pinned_window = None
        self._pinned_messages_btn = OptionalButton(
            self.conversation_panel, self.main_window, "chat", "pinned_messages_title",
            label=self.main_window.i18n.t("pinned_messages_title"),
        )
        self._pinned_messages_btn.Bind(wx.EVT_BUTTON, self._on_show_pinned_messages)
        sizer.Add(self._pinned_messages_btn, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 5)

    def _begin_pinned_messages_visit(self, *, reset_history=True):
        # A fresh identity also rejects A -> B -> A responses from the first visit.
        self._pinned_visit = object()
        self._pinned_request = None
        self._pinned_snapshot_known = False
        self._pinned_messages = []
        self._pinned_deferred_read = {}
        if reset_history:
            self._pinned_extra_history_ids = set()
        self._update_pinned_messages_button()

    def _update_pinned_messages_button(self):
        button = getattr(self, "_pinned_messages_btn", None)
        if button is None:
            return
        i18n = self.main_window.i18n
        jid = (self.conversation or {}).get("remoteJid")
        button.Enable(not any(job[0] == jid for job in getattr(self, "_pinned_writes", ())))
        label = (i18n.t("pinned_messages_count").format(count=len(self._pinned_messages))
                 if self._pinned_snapshot_known else i18n.t("pinned_messages_title"))
        if button.GetLabel() != label:
            button.SetLabel(label)
            self.conversation_panel.Layout()

    def _load_pinned_messages(self, *, announce=False, show=False):
        if not self.conversation:
            return
        jid = self.conversation.get("remoteJid", "")
        if any(job[0] == jid for job in getattr(self, "_pinned_writes", ())):
            pending = self._pinned_deferred_read
            self._pinned_deferred_read = {
                "announce": announce or pending.get("announce", False),
                "show": show or pending.get("show", False),
            }
            return
        visit = getattr(self, "_pinned_visit", None)
        request = self._pinned_request = object()

        if jid.endswith("@newsletter"):
            # A channel's pins are server ids of its updates, read with its role
            # (channel_conversation.py).
            def read_channel():
                channel = self._read_channel_state(jid)
                wx.CallAfter(self._finish_channel_pins_read, jid, visit, request, channel,
                             announce, show)

            self.main_window._msg_bg_executor.submit(read_channel)
            return

        def read():
            try:
                messages = self.main_window.get_pinned_messages(jid)
            except Exception:
                # Do not log the exception: HTTP URLs contain credentials.
                logging.warning("[pinned-messages] could not read the linked device's pins")
                messages = None
            wx.CallAfter(self._finish_pinned_messages_read, jid, visit, request,
                         messages, announce, show)

        self.main_window._msg_bg_executor.submit(read)

    def _finish_channel_pins_read(self, jid, visit, request, channel, announce, show):
        if (getattr(self.main_window, "_shutting_down", False)
                or visit is not self._pinned_visit or request is not self._pinned_request
                or (self.conversation or {}).get("remoteJid") != jid):
            return
        self._finish_pinned_messages_read(jid, visit, request,
                                          self._channel_pins_from(jid, channel), announce, show)

    def _finish_pinned_messages_read(self, jid, visit, request, messages, announce, show):
        if (getattr(self.main_window, "_shutting_down", False)
                or visit is not self._pinned_visit or request is not self._pinned_request
                or (self.conversation or {}).get("remoteJid") != jid):
            return
        visible = conversation_in_view(self)
        i18n = self.main_window.i18n
        if messages is None:
            if show and visible:
                self.main_window.output(i18n.t("pinned_messages_failed"))
            return
        self._pinned_messages = messages
        self._pinned_snapshot_known = True
        changed = self._apply_pinned_message_flags()
        self._update_pinned_messages_button()
        if changed:
            self._repaint_or_repopulate(changed)
        self._refresh_pinned_messages_window()
        if not visible:
            return
        if show:
            self._show_pinned_messages_picker()
        elif announce and messages and announce_pinned_count(getattr(self.main_window, "settings", None)):
            self.main_window.output(
                i18n.t("pinned_messages_notice").format(count=len(messages)))

    def _apply_pinned_message_flags(self):
        """Reapply the authoritative snapshot after a background history refresh."""
        if not getattr(self, "_pinned_snapshot_known", False) or not self.conversation:
            return []
        pins = {(m.get("key") or {}).get("id") for m in self._pinned_messages}
        records = self.conversation.get("messages", {}).get("messages", {}).get("records", [])
        changed = set()
        materialized = list(records) + list(getattr(self, "_sorted_messages", []))
        for message in materialized:
            mid = (message.get("key") or {}).get("id")
            if not mid:
                continue
            pinned = mid in pins
            if bool(message.get("pinInChat")) != pinned:
                message["pinInChat"] = pinned
                changed.add(mid)
        return sorted(changed)

    def _pinned_message_state_changed(self, message, jid=None):
        self._pinned_messages_state_changed([message], jid)

    def _pinned_messages_state_changed(self, messages, jid=None):
        """Keep optimistic actions and rollback in step with the overview."""
        if (not hasattr(self, "_pinned_messages")
                or (jid is not None and (self.conversation or {}).get("remoteJid") != jid)):
            return
        self._pinned_request = None  # a read predating this action is stale
        pins = {(m.get("key") or {}).get("id"): m for m in self._pinned_messages}
        for message in messages:
            mid = (message.get("key") or {}).get("id")
            if mid and message.get("pinInChat"):
                pins[mid] = message
            else:
                pins.pop(mid, None)
        self._pinned_messages = list(pins.values())
        self._update_pinned_messages_button()
        self._refresh_pinned_messages_window()

    def _refresh_pinned_messages_window(self):
        # Optimistic unpins can be rolled back after the action returns;
        # authoritative reads can arrive while the modal window stays open.
        dialog, jid = getattr(self, "_pinned_window", None) or (None, "")
        if dialog is not None and (self.conversation or {}).get("remoteJid") == jid:
            dialog.pins_changed()

    def _begin_pinned_message_write(self, jid):
        job = (jid, object())
        if not hasattr(self, "_pinned_writes"):
            self._pinned_writes = set()
        self._pinned_writes.add(job)
        self._pinned_request = None
        self._update_pinned_messages_button()
        return job

    def _finish_pinned_message_write(self, job):
        self._pinned_writes.discard(job)
        if getattr(self.main_window, "_shutting_down", False):
            return
        self._update_pinned_messages_button()
        if (getattr(self, "_pinned_visit", None) is not None
                and (self.conversation or {}).get("remoteJid") == job[0]
                and not any(item[0] == job[0] for item in self._pinned_writes)):
            pending = self._pinned_deferred_read
            self._pinned_deferred_read = {}
            self._load_pinned_messages(**pending)

    def _on_show_pinned_messages(self, event):
        self._load_pinned_messages(show=True)

    def _show_pinned_messages_picker(self):
        """The pinned messages window: the message list's own menu and keys on
        each pin (ui/dialogs/pinned_messages_dialog.py). Enter, or an action
        that belongs in the conversation (reply, edit...), closes it on the
        message; that action then runs there."""
        from ui.dialogs.pinned_messages_dialog import PinnedMessagesDialog
        i18n = self.main_window.i18n
        if not self._pinned_messages:
            self.main_window.output(i18n.t("pinned_messages_empty"))
            return
        visit = self._pinned_visit
        dialog = PinnedMessagesDialog(self, self.main_window)
        # Kept for close_locked_pinned_window(), with the chat it lists.
        self._pinned_window = (dialog, (self.conversation or {}).get("remoteJid", ""))
        try:
            result = dialog.ShowModal()
            target, then = dialog.target, dialog.then
        finally:
            self._pinned_window = None
            dialog.Destroy()
        if (result != wx.ID_OK or target is None or visit is not self._pinned_visit
                or getattr(self.main_window, "_shutting_down", False)):
            return
        self._jump_to_pinned_message(target)
        if then is not None:
            then()

    def close_locked_pinned_window(self, jids=None):
        """Locking the vault closes the pinned messages window of a chat it
        hides (MainWindow.lock_chat_vault), or, with *jids*, of a chat the
        phone has just locked (core/remote_chat_lock.py; its aliases), which
        closes even with the vault open, as its conversation does: left open,
        it kept listing that chat's pins over the main list."""
        dialog, jid = getattr(self, "_pinned_window", None) or (None, "")
        if dialog is None:
            return
        if jid in jids if jids is not None else self.main_window.is_chat_hidden_by_vault(jid):
            dialog.close_for_lock()

    def _jump_to_pinned_message(self, message):
        index = self._resident_message_index(message)
        if index >= 0:
            self._focus_message_row(index)

    def _resident_message_index(self, message):
        """Where *message* is in the message list, adding an old pin outside
        the loaded history to it first; -1 when it has no id."""
        mid = (message.get("key") or {}).get("id")
        if not mid:
            return -1
        index = self._find_index_by_msg_id(mid)
        if index < 0:
            # Keep existing content/star/media metadata when the message is already resident.
            records = self.conversation.get("messages", {}).get("messages", {}).get("records", [])
            if not any((m.get("key") or {}).get("id") == mid for m in records):
                self._merge_history_into_records([message])
                # A single old pin is not a contiguous page from the local DB.
                # Do not let the history loader count it as a consumed DB row.
                self._pinned_extra_history_ids.add(mid)
            self._pinned_jump_id = mid
            try:
                self.populate_messages(preserve_focus=True)
            finally:
                self._pinned_jump_id = ""
            index = self._find_index_by_msg_id(mid)
        return index
