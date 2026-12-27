"""Pinned-message overview, visit-scoped reads and explicit history navigation."""

import logging
import wx

from ui.optional_button import OptionalButton, action_available
from core.conversation_view import conversation_in_view


def announce_pinned_count(settings) -> bool:
    """Settings > Spoken content: say how many messages are pinned when a
    chat opens (on unless the person turned it off)."""
    return bool((settings or {}).get("speech_content", {}).get("announce_pinned_messages", True))


def pinned_button_wanted(snapshot_known: bool, count: int) -> bool:
    """The pinned messages button exists only for a chat known to have pins.

    A chat whose pins are not read yet is not "0 pinned": the button stays out
    until the answer says there is at least one, so it never shows the count of
    the chat before, nor a count of 0.
    """
    return bool(snapshot_known and count > 0)


class PinnedMessagesMixin:
    def _init_pinned_messages_button(self, sizer):
        self._pinned_messages = []
        self._pinned_visit = None
        self._pinned_request = None
        self._pinned_snapshot_known = False
        self._pinned_read_failed = False
        self._pinned_announce_pending = False
        self._pinned_announce_done = False
        self._pinned_inflight = None
        self._pinned_followup = None
        self._pinned_writes = set()
        self._pinned_deferred_read = {}
        self._pinned_window = None
        self._pinned_messages_btn = OptionalButton(
            self.conversation_panel, self.main_window, "chat", "pinned_messages_title",
            label=self.main_window.i18n.t("pinned_messages_title"),
        )
        self._pinned_messages_btn.Bind(wx.EVT_BUTTON, self._on_show_pinned_messages)
        sizer.Add(self._pinned_messages_btn, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 5)
        # Out of the Tab order and the accessibility tree until a read says the
        # chat has pins (_update_pinned_messages_button).
        self._pinned_messages_btn.Hide()

    def _begin_pinned_messages_visit(self, *, reset_history=True):
        # A fresh identity also rejects A -> B -> A responses from the first visit.
        self._pinned_visit = object()
        self._pinned_request = None
        self._pinned_deferred_read = {}
        self._pinned_read_failed = False
        # The opening announcement belongs to one visit: asked for by the first
        # load that wants it, said by the first accepted answer, never again.
        self._pinned_announce_pending = False
        self._pinned_announce_done = False
        self._pinned_inflight = None
        self._pinned_followup = None
        if reset_history:
            self._pinned_snapshot_known = False
            self._pinned_messages = []
            self._pinned_extra_history_ids = set()
        # else: the same chat chosen again. What is known about its pins stays
        # until the new read answers, so the button does not go away and come back.
        self._update_pinned_messages_button()

    def _update_pinned_messages_button(self):
        button = getattr(self, "_pinned_messages_btn", None)
        if button is None:
            return
        i18n = self.main_window.i18n
        jid = (self.conversation or {}).get("remoteJid")
        button.Enable(not any(job[0] == jid for job in getattr(self, "_pinned_writes", ())))
        wanted = pinned_button_wanted(self._pinned_snapshot_known, len(self._pinned_messages))
        relayout = False
        if action_available(button) != wanted:
            if not wanted and button.HasFocus():
                # Leaving it would hand the focus to whatever follows in Tab
                # order; the message field is where a chat's focus belongs.
                self._focus_composer()
            button.Show(wanted)
            relayout = True
        if wanted:
            label = i18n.t("pinned_messages_count").format(count=len(self._pinned_messages))
            if button.GetLabel() != label:
                button.SetLabel(label)
                relayout = True
        if relayout:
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
        if announce and not self._pinned_announce_done:
            # Kept for the visit, not for this request: an event that makes this
            # read stale starts another one, and that answer says the count.
            self._pinned_announce_pending = True
        running = self._pinned_inflight
        if running is not None and running[0] is visit and running[2] == jid:
            # One read at a time per chat: a burst of events (or a second ask
            # for the same chat) is remembered and answered by a single read
            # after the running one ends, and only if that one was made stale.
            if not (show or announce):
                # A plain reload: the running read may not have seen what
                # caused it, so its answer is not accepted (latest ask wins).
                self._pinned_request = None
                show = show or running[3]       # the picker the running read was to open
            pending = self._pinned_followup or {}
            self._pinned_followup = {
                "announce": announce or pending.get("announce", False),
                "show": show or pending.get("show", False),
            }
            return
        request = self._pinned_request = object()
        self._pinned_inflight = (visit, request, jid, show)

        if jid.endswith("@newsletter"):
            # A channel's pins are server ids of its updates, read with its role
            # (channel_conversation.py).
            def read_channel():
                try:
                    channel = self._read_channel_state(jid)
                except Exception:
                    wx.CallAfter(self._finish_pinned_messages_read, jid, visit, request, None, show)
                    return
                wx.CallAfter(self._finish_channel_pins_read, jid, visit, request, channel, show)

            self._submit_pinned_read(read_channel)
            return

        def read():
            try:
                messages = self.main_window.get_pinned_messages(jid)
            except Exception:
                # Do not log the exception: HTTP URLs contain credentials.
                logging.warning("[pinned-messages] could not read the linked device's pins")
                messages = None
            wx.CallAfter(self._finish_pinned_messages_read, jid, visit, request,
                         messages, show)

        self._submit_pinned_read(read)

    def _submit_pinned_read(self, work):
        try:
            self.main_window._msg_bg_executor.submit(work)
        except RuntimeError:
            self._pinned_inflight = None        # the executor is closed (shutdown)

    def _pinned_read_ended(self, request):
        """The running read has answered (accepted or not): what was asked for
        meanwhile, or None."""
        running = self._pinned_inflight
        if running is None or running[1] is not request:
            return None
        self._pinned_inflight = None
        follow, self._pinned_followup = self._pinned_followup, None
        return follow

    def _finish_channel_pins_read(self, jid, visit, request, channel, show):
        try:
            messages = self._channel_pins_from(jid, channel)
        except Exception:
            logging.warning("[pinned-messages] could not read the channel's pins")
            messages = None             # a failed read, so the next ask is not left waiting
        self._finish_pinned_messages_read(jid, visit, request, messages, show)

    def _finish_pinned_messages_read(self, jid, visit, request, messages, show):
        follow = self._pinned_read_ended(request)
        if getattr(self.main_window, "_shutting_down", False) or visit is not self._pinned_visit:
            return
        if request is not self._pinned_request or (self.conversation or {}).get("remoteJid") != jid:
            if follow and (self.conversation or {}).get("remoteJid") == jid:
                self._load_pinned_messages(**follow)       # the one read a burst of events asked for
            return
        show = show or bool(follow and follow.get("show"))
        visible = conversation_in_view(self)
        i18n = self.main_window.i18n
        if messages is None:
            self._pinned_read_failed = True
            # A later retry is not the opening of the chat any more.
            self._pinned_announce_pending = False
            if show and visible:
                self.main_window.output(i18n.t("pinned_messages_failed"))
            return
        announce = self._pinned_announce_pending
        if announce:
            self._pinned_announce_pending = False
            self._pinned_announce_done = True
        self._pinned_messages = messages
        self._pinned_snapshot_known = True
        self._pinned_read_failed = False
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
        if not self._pinned_snapshot_known or self._pinned_announce_pending:
            # The overview was never read (a failed read, or one made stale just
            # above), or the opening read still owes its announcement: this event
            # is a reason to ask again, once, so the button does not stay hidden
            # in a chat that has a pin and the latest count is what is said.
            self._load_pinned_messages(announce=False)

    def retry_failed_pinned_read(self):
        """Ask again after a read failed, when something else refreshed the open
        chat (a sync). One read per refresh; never a timer or a loop."""
        if self._pinned_read_failed and not self._pinned_snapshot_known and self.conversation:
            self._pinned_read_failed = False
            self._load_pinned_messages(announce=False)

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
            self._refocus_after_pinned_window(visit)
        if (result != wx.ID_OK or target is None or visit is not self._pinned_visit
                or getattr(self.main_window, "_shutting_down", False)):
            return
        self._jump_to_pinned_message(target)
        if then is not None:
            then()

    def _refocus_after_pinned_window(self, visit):
        """The window returns the focus to the button that opened it. When its
        last pin was removed there, the button is gone: the message field gets
        it, if this chat is still the one on screen (a vault lock or the end of
        the app closes the window too)."""
        button = getattr(self, "_pinned_messages_btn", None)
        if (button is None or action_available(button) or visit is not self._pinned_visit
                or getattr(self.main_window, "_shutting_down", False)
                or not conversation_in_view(self)):
            return
        self._focus_composer()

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
