"""MessageActionsMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

Moved verbatim out of ui/conversations.py. Methods run with ``self`` bound to
the ConversationsPanel instance, so every attribute set in
ConversationsPanel.__init__/init_UI is available here.
"""

from ui.shortcut_bindings import set_shortcut_label
import copy
import logging
import threading
import time
import uuid
import wx
from core.message_edit import (
    EDIT_UI_WINDOW_SECONDS,
    edit_kind,
    edit_window_open,
)
from core.message_queue import PendingMessage
from core.pending_timestamp import pending_send_timestamp
from core.message_resend import RESEND_DATA_KEY, resend_request
from core.reply_failure import is_missing_quote_failure
from ui.conversation_panel.typing_row import append_message_row, message_row_count
from app_paths import data_path
from ui.conversation_panel.list_bulk import write_rows_deleted
from ui.conversation_panel.media_paths import (
    discard_nr_pending_resend)
from core.utils import to_editor_line_endings
from core.notification_sync import retire_message_notifications
from main_window.status_bar import send_failures_changed
from core.message_insert import delete_again_if_deleted
from core.ordered_db_writes import deletes_so_far, submit_db_write
from core.remote_message_state import chat_aliases
from core.server_event_journal import op_delete_messages


class MessageActionsMixin:
    """Message actions that change state: star, pin, delete, cancel, edit and
    resend.
    """

    def _persist_message_local_flag(self, jid: str, msg: dict):
        """Persist a message-level, locally-mutated field (e.g. "starred",
        "pinInChat") to that message's own row in the database.

        _schedule_save() only ever calls db.upsert_chat() — it writes chat
        metadata (name, unreadCount, last message preview, ...), never an
        individual row in the messages table. Meanwhile navigate_to_conversation()
        unconditionally reloads a conversation's messages fresh from the
        database every time it's opened. Without this, a flag toggled here
        lived only in the in-memory dict — correct until the user left and
        reopened the conversation (or any resync replaced the in-memory
        records), at which point it silently reverted, e.g. a starred
        message's context-menu item going back to "Favoritar" instead of
        staying "Desfavoritar".

        Runs on a background thread — db.insert_message() blocks the caller
        until the write completes (see DatabaseBridge), and this is always
        called from a UI event handler.
        """
        self._persist_message_local_flags(jid, [msg])

    def _persist_message_local_flags(self, jid: str, msgs: list):
        """Bulk form of _persist_message_local_flag() — persists several
        messages' locally-mutated flags on ONE background thread.

        The single-message version delegates here so both share one code
        path. It exists because the mass actions apply a flag to an entire
        selection at once: doing that through the single-message helper spun
        up one thread per message, and every one of them then blocked on the
        same serialized DatabaseBridge connection anyway (see its docstring —
        writes go through a single connection with a per-write asyncio.Lock),
        so the threads bought nothing and only multiplied.
        """
        db = getattr(self.main_window, "db", None)
        if db is None or not msgs:
            return
        records = [dict(m) for m in msgs]
        before = deletes_so_far(self.main_window)

        def _do(j=jid, records=records):
            for record in records:
                try:
                    db.insert_message(j, record)
                    delete_again_if_deleted(self.main_window, before, j, record)
                except Exception as exc:
                    logging.warning("[_persist_message_local_flag] failed for %s: %s", j, exc)
        threading.Thread(target=_do, daemon=True, name="message_actions-persist_message_local_flags").start()

    def _on_menu_star(self, msg: dict):
        if self._reject_system_event_action(msg):
            return
        jid = self.conversation.get("remoteJid", "")
        if jid:
            self._sync_message_stars(jid, [msg], not bool(msg.get("starred")))

    def _on_menu_pin_message(self, msg: dict):
        """Pin/unpin a message via WhatsApp's own message-pin feature.

        Unlike a private star, this is visible to every
        other participant in the chat, so it goes through the WPPConnect API
        — applied optimistically like conversation pin/unpin
        (_sync_pin_to_server), and rolled back if the server rejects it.
        """
        if self._reject_system_event_action(msg):
            return
        jid = self.conversation.get("remoteJid", "") if self.conversation else ""
        if not jid:
            return
        channel = jid.endswith("@newsletter")
        if channel and not self._can_pin_channel_update(msg):
            # Only a channel's owner and admins pin its updates.
            self.main_window.output(self.main_window.i18n.t("channel_pin_admins_only"))
            return
        pin = not bool(msg.get("pinInChat"))
        msg["pinInChat"] = pin
        self._pinned_message_state_changed(msg)
        self.main_window._schedule_save()
        self._persist_message_local_flag(jid, msg)
        self._repaint_or_repopulate([msg.get("key", {}).get("id", "")])

        msg_key = dict(msg.get("key", {}))

        job = self._begin_pinned_message_write(jid)
        def _do(m=msg, k=msg_key, j=jid, p=pin):
            try:
                ok = (self._write_channel_pin(j, m, p) if channel
                      else self.main_window.pin_message(j, k, p))
            except Exception:
                logging.warning("[pin-message] write failed")
                ok = False
            if not ok:
                wx.CallAfter(self._on_pin_message_failed, m, p, j)
            wx.CallAfter(self._finish_pinned_message_write, job)

        threading.Thread(target=_do, daemon=True, name="message_actions-on_menu_pin_message").start()

    def _on_pin_message_failed(self, msg: dict, attempted_pin: bool, jid=None):
        """Roll back an optimistic pin/unpin the server rejected (main thread)."""
        msg["pinInChat"] = not attempted_pin
        jid = jid or (self.conversation or {}).get("remoteJid", "")
        self._pinned_message_state_changed(msg, jid)
        if jid:
            self._persist_message_local_flag(jid, msg)
        self.main_window._schedule_save()
        if (self.conversation or {}).get("remoteJid") == jid:
            self._repaint_or_repopulate([msg.get("key", {}).get("id", "")])
        i18n = self.main_window.i18n
        wx.MessageBox(
            i18n.t("pin_message_failed" if attempted_pin else "unpin_message_failed"),
            i18n.t("pin_message" if attempted_pin else "unpin_message").replace("&", ""),
            wx.OK | wx.ICON_WARNING,
        )

    def remove_messages_by_id(self, msg_ids: set, focus_previous: bool = False):
        """Remove every row whose key.id is in msg_ids from messages_list,
        _sorted_messages, _all_sorted_messages and self.conversation's
        records (plus the DB copy) — keeping the unread-separator index and
        pagination offset in sync with whatever just disappeared.

        Shared by the delete flow (delete_flow.py) (single message, user-initiated)
        and MainWindow._mirror_remote_deletions() (a batch mirrored in from
        a phone-side deletion detected by the periodic poll).

        focus_previous=True re-focuses whatever row the user was actually on,
        adjusted for the rows that just disappeared, once done — WITHOUT
        calling messages_list.SetFocus(), so a background-triggered removal
        never steals keyboard focus from wherever the user actually is right
        now (e.g. the message field). Only when the row that was focused is
        itself one of the removed ones does this fall back to landing just
        before the earliest removed row (or row 0 if the removal started at
        the top) — the correct behaviour for the user-initiated single-delete
        path, where the deleted message IS what was focused. Without this
        distinction, _mirror_remote_deletions()'s 60s periodic poll yanked the
        user's focus to wherever the earliest of THAT PASS's removed messages
        happened to sit — often nowhere near what the user was actually
        reading — every time it mirrored so much as one stale message.
        """
        if not msg_ids:
            return
        # A notification that shows one of these messages must not outlive it.
        retire_message_notifications(
            self.main_window, (self.conversation or {}).get("remoteJid", ""), msg_ids)
        # A fourth-option note (neural reduction failed, user chose to keep
        # it pending) leaves voice_messages/<id>.resend.enc behind; every
        # row-removal path (delete, successful resend) ends its need for it.
        for _removed_id in msg_ids:
            discard_nr_pending_resend(data_path("voice_messages"), _removed_id)
        if hasattr(self, "close_ai_media"):
            self.close_ai_media(message_ids=msg_ids)
        # Stop playback before touching the list — a currently-playing audio
        # message may not even be in _sorted_messages any more (pagination
        # can scroll it out while it keeps playing in the background), so
        # this must not be gated on the row actually being found below.
        self._stop_playback_for_removed_messages(msg_ids)
        # Drop the removed ids from the selection too. The selection mode
        # (issue #99) is *derived* from this set being non-empty, so an id left
        # behind by a message that no longer exists keeps plain Space silently
        # in selecting mode on a conversation where nothing is selected and
        # nothing ever announced the mode turning on — reachable without any
        # user action at all, via _mirror_remote_deletions()'s 60s poll.
        self.selected_messages.difference_update(msg_ids)
        indices = sorted(
            i for i, m in enumerate(self._sorted_messages)
            if isinstance(m, dict) and m.get("key", {}).get("id") in msg_ids
        )
        # An id with no row on screen still has to leave `records` and the DB.
        # This used to `return` here, and that turned _mirror_remote_deletions()
        # into a permanent no-op loop: the ids it mirrors are the ones the phone
        # no longer has, and those are routinely NOT rendered rows — a reaction
        # or other non-displayable record (_is_displayable_message()), or a
        # message paginated out of the current window. Nothing was removed, so
        # the next poll found exactly the same ids missing, and the next, and
        # the next. Measured on a real session: the same 21 ids re-reported
        # every 60s, sixty times in one log, each round paying a
        # get-messages?count=200 round trip and printing a line claiming a
        # removal that never happened.
        #
        # Only the row-level work below is conditional now. Everything from
        # `if self.conversation:` on is unconditional, because it is what makes
        # the removal stick.
        earliest = indices[0] if indices else -1
        _preserved_msg_id = self._focused_msg_id() if focus_previous else ""
        _preserved_idx = self.messages_list.GetFocusedItem() if focus_previous else -1
        _preserved_was_separator = (
            focus_previous and self._unread_sep_idx >= 0
            and _preserved_idx == self._unread_sep_idx
        )
        # Keep the unread-separator index and the full (unpaginated) message
        # list in sync with the rows that just disappeared. Without this,
        # every later consumer of _unread_sep_idx (focus handling, the
        # dismiss timer, on_incoming_message's separator relocation) kept
        # operating on pre-delete rows — off by one for every message
        # deleted above the separator — and _load_more_messages()/
        # _load_older_messages() could re-introduce a just-deleted message
        # from the still-stale _all_sorted_messages on the next scroll-to-top.
        removed_rows = []
        # The classic list raises focus events while its rows go, and their
        # handlers read _sorted_messages: a row and its message go together.
        in_block = hasattr(self.messages_list, "delete_rows")
        for idx in reversed(indices):
            self._sorted_messages.pop(idx)
            if in_block:
                removed_rows.append(idx)
            else:
                self.messages_list.DeleteItem(idx)
            if self._unread_sep_idx >= 0 and idx < self._unread_sep_idx:
                self._unread_sep_idx -= 1
        write_rows_deleted(self.messages_list, removed_rows)
        for i in range(len(self._all_sorted_messages) - 1, -1, -1):
            m = self._all_sorted_messages[i]
            if isinstance(m, dict) and m.get("key", {}).get("id") in msg_ids:
                self._all_sorted_messages.pop(i)
                if i < self._messages_offset:
                    self._messages_offset -= 1
        if self.conversation:
            records = (
                self.conversation.get("messages", {})
                .get("messages", {})
                .get("records", [])
            )
            had_failed = any(m.get("_send_failed") for m in records
                             if isinstance(m, dict) and m.get("key", {}).get("id") in msg_ids)
            self.conversation["messages"]["messages"]["records"] = [
                m for m in records
                if m.get("key", {}).get("id") not in msg_ids
            ]
            if had_failed:           # a failed send left: the status bar's count drops now
                send_failures_changed(self.main_window)
            # One change for all the ids, off the window's thread: durable,
            # in order, and hidden from reads until the database has it
            # (core/ordered_db_writes.py). It used to be one blocking call per id.
            submit_db_write(self.main_window, op_delete_messages(
                chat_aliases(self.main_window, self.conversation.get("remoteJid", "")), msg_ids))

            # The chat list's preview text and sort position both fall back to
            # chat["lastMessage"]/["t"] — without recomputing them here, a
            # deleted message kept showing as the preview and kept the chat
            # pinned at its old (now stale) position until the next full sync.
            jid = self.conversation.get("remoteJid", "")
            if jid:
                # The chat row is written by the debounced save, not here on
                # the window's thread (the same as clearing a chat).
                self.main_window._recompute_chat_last_message(jid, persist=False)
                self.main_window._schedule_save(dirty_jid=jid)
                self.main_window._schedule_set_chats()

        if focus_previous and indices:
            # `and indices`: with no row removed there is nothing to adjust
            # focus for, and calling Focus()/Select() on the row the user is
            # already sitting on fires EVT_LIST_ITEM_FOCUSED for a move that
            # did not happen — the screen reader re-announces the row and the
            # selection sound fires again. Reached whenever the ids being
            # removed are all off-screen, which is the ordinary case for
            # _mirror_remote_deletions().
            count = self.messages_list.GetItemCount()
            if count > 0:
                new_focus = -1
                if _preserved_msg_id and _preserved_msg_id not in msg_ids:
                    for idx, m in enumerate(self._sorted_messages):
                        if isinstance(m, dict) and m.get("key", {}).get("id") == _preserved_msg_id:
                            new_focus = idx
                            break
                elif _preserved_was_separator and self._unread_sep_idx >= 0:
                    new_focus = self._unread_sep_idx
                if new_focus < 0:
                    # The row that was focused is itself among the removed
                    # ones (or nothing usable was focused) — land just before
                    # the earliest removed row, same as before this fix.
                    new_focus = min(max(earliest - 1, 0), count - 1)
                self.messages_list.Focus(new_focus)
                self.messages_list.Select(new_focus, True)
                self.messages_list.EnsureVisible(new_focus)

    def _on_accel_edit_message(self, event):
        """Alt+E: enter edit mode for the focused own text message."""
        index = self.messages_list.GetFirstSelected()
        if index < 0 or index >= len(self._sorted_messages):
            return
        msg = self._sorted_messages[index]
        if self._is_separator(msg):
            return
        if not msg.get("key", {}).get("fromMe", False):
            return
        if is_missing_quote_failure(msg):
            self._on_restore_unsent_reply(msg)
            return
        if edit_kind(msg) is None:
            return
        if not edit_window_open(msg.get("messageTimestamp")):
            # Said out loud: a shortcut that silently does nothing reads as a
            # broken shortcut to a screen-reader user, and this is by far the
            # most common reason an own text message cannot be edited.
            self.main_window.output(
                self.main_window.i18n.t("edit_window_expired").format(
                    minutes=EDIT_UI_WINDOW_SECONDS // 60),
                interrupt=True,
            )
            return
        self._on_menu_edit_message(index, msg)

    def _on_menu_edit_message(self, index: int, msg: dict):
        """Enter edit mode: pre-fill message field with message text."""
        if is_missing_quote_failure(msg):
            self._on_restore_unsent_reply(msg)
            return
        if edit_kind(msg) == "caption":
            # The raw caption, not _get_message_content(): for media that is
            # the row as the list reads it (type, file name, size), none of
            # which is part of what gets edited.
            body = msg.get("message") or {}
            content = next(
                ((body.get(k) or {}).get("caption") or ""
                 for k in ("imageMessage", "videoMessage", "documentMessage")
                 if isinstance(body.get(k), dict)),
                "",
            )
        else:
            content = self._get_message_content(msg) or ""
            # Strip any leading quote block (from a previous reply prefix)
            if content.startswith("> ") and "\n" in content:
                content = content[content.index("\n") + 1:]

        self._editing_message_id    = msg.get("key", {}).get("id", "")
        # Captured now, from the message the user chose: by the time the edit
        # is saved a sync may have paginated the row out, and the caption rule
        # (no mentions — see _apply_message_edit) must hold regardless.
        self._editing_is_caption    = edit_kind(msg) == "caption"

        # Seed the pending-mention state from the message being edited. The
        # pre-filled text shows mentions as "@DisplayName" (that is what
        # _get_message_content renders), and _build_mention_payload maps those
        # back to "@phone" on save — but only for JIDs it knows about. Without
        # this, changing a single word in a message that mentioned someone
        # stripped every mention from it. Uses the raw list rather than
        # _extract_mentions() so an @todos message keeps all its participants.
        self._pending_mentions.clear()
        self._pending_mention_display_names.clear()
        for jid in self._raw_mentioned_jids(msg):
            if not jid or jid in self._pending_mentions:
                continue
            self._pending_mentions.append(jid)
            self._pending_mention_display_names[jid] = self._get_participant_name(jid)
        self._rebuild_mention_pills()

        # Stored text uses bare newlines; the field wants CRLF so the screen
        # reader can arrow through a multi-line message being edited.
        self.message_field.SetValue(to_editor_line_endings(content))
        self.message_field.SetInsertionPointEnd()
        self.message_field.SetFocus()

        # Show cancel button so the user knows they're in edit mode
        self._cancel_edit_btn.Show()
        self.conversation_panel.Layout()

    def _on_accel_resend_message(self, event=None):
        """Ctrl+Shift+Y (configurable): Try sending again, on the focused
        message — said when that message has nothing to send again, rather
        than a key that silently does nothing."""
        index = self.messages_list.GetFirstSelected()
        if index < 0 or index >= len(self._sorted_messages):
            return
        msg = self._sorted_messages[index]
        if self._is_separator(msg) or resend_request(msg) is None:
            self.main_window.output(self.main_window.i18n.t("resend_not_available"), interrupt=True)
            return
        self._on_menu_resend_message(msg)

    def _on_menu_send_nr_pending_raw(self, msg: dict):
        """Fourth-option kept-pending note: send the ORIGINAL audio as a
        voice note, without any noise reduction — an explicit per-action
        user choice (Fran 18:35), never automatic. The actual work lives
        with the retry: voice_recording._send_nr_pending_raw."""
        request = resend_request(msg)
        if request is None or request[0] != "media":
            self.main_window.output(
                self.main_window.i18n.t("resend_not_available"), interrupt=True)
            return
        remote_jid = (msg.get("key") or {}).get("remoteJid", "")
        if not remote_jid:
            return
        _kind, path, _media_type, _caption = request
        self._send_nr_pending_raw(msg, remote_jid, path)

    def _on_menu_resend_message(self, msg: dict):
        """Manually send again an own message whose send failed or WinZapp
        never confirmed — the other recovery option besides dismissing it
        outright (see delete_flow.py,
        which already treats this state as nothing-to-revoke). A text goes
        as its wire text; an attachment as the file it was sent from
        (core/message_resend.py), through the attachment panel's own path; a
        voice message, contact card or poll as what its row was sent with.

        Deliberately does not attempt to preserve a quote or @mentions the
        original had: rebuilding those faithfully from contextInfo is more
        machinery than a rare manual recovery action warrants, and this
        must not read the composer's own current _quoted_message/
        _pending_mentions state either — those describe whatever the user
        is composing right now, unrelated to the row being resent. A resend
        goes out as plain text; if the quote mattered, the user can reply
        again themselves.
        """
        request = resend_request(msg)
        if request is None:
            return
        remote_jid = msg.get("key", {}).get("remoteJid", "") or (
            self.conversation.get("remoteJid", "") if self.conversation else ""
        )
        if not remote_jid:
            return

        # Read the WIRE text, never _get_message_content() — that one returns
        # what the LIST shows, which is not what was sent:
        #   * link_preview_text() ADDS the preview WhatsApp resolved for
        #     the URL, (title, domain, description), before or after the text, by setting. Resending that
        #     would deliver WhatsApp's own preview card to the recipient as
        #     literal characters in the message body.
        #   * _resolve_mentions_in_text() turns the stored "@554899..." back
        #     into "@João" for display. Resending that sends a literal
        #     "@João" — no mention, and a name string WhatsApp never saw.
        # The raw body has neither, so the "> " strip the edit path needs is
        # not needed here either (nothing in the send path ever writes that
        # prefix into message.conversation) — and doing it would silently
        # truncate a message from a user who legitimately types quote-style
        # lines.
        content = request[1] if request[0] == "text" else ""

        if request[0] == "media":
            _kind, path, media_type, caption = request
            if media_type == "audio" and msg.get("_nr_pending_retry"):
                # A fourth-option note: "Try sending again" means RETRY THE
                # PROCESSING (the whole point of keeping it pending), not
                # resending the unprocessed audio. _retry_nr_pending re-runs
                # the neural reduction off the UI thread and only then
                # dispatches; if it fails again the row stays pending.
                self._retry_nr_pending(msg, remote_jid, path)
                return
            if media_type == "audio" and msg.get("_nr_processed_voice"):
                # A note that ALREADY went through the pipeline (handoff
                # product): "Try sending again" resends THOSE bytes as a
                # voice note — ptt, quote, channels — never re-reduced,
                # never the generic attachment path below (review 18:47,
                # contract 4).
                self._resend_processed_voice(msg, remote_jid, path)
                return
            # Only once the copy is queued: a file that can no longer be sent
            # (too large now) keeps its failed row instead of vanishing.
            if self._send_attachment_file(remote_jid, path, media_type, caption, None):
                self._drop_resent_row(msg)
                self.main_window._schedule_set_chats()
                # After the focus move remove_messages_by_id() made, or the
                # focus announcement cuts it off.
                wx.CallAfter(self.main_window.output, self.main_window.i18n.t("resend_started"),
                             interrupt=True)
            return

        if request[0] == "voice":
            _kind, path, mimetype = request
            self._resend_voice_copy(msg, remote_jid, path, mimetype)
            return

        local_id = str(uuid.uuid4())
        if request[0] == "text":
            row = {"messageType": "conversation", "message": {"conversation": content}}
            pending = PendingMessage(local_id, remote_jid, text=content)
        else:
            row = {"messageType": msg.get("messageType"),
                   "message": copy.deepcopy(msg.get("message") or {}),
                   RESEND_DATA_KEY: request}
            pending = PendingMessage(
                local_id, remote_jid,
                **{"contact_info" if request[0] == "contact" else "poll": request[1]})
        self._send_row_again(msg, row, pending)

    def _drop_resent_row(self, msg: dict):
        """Remove the row of a message that was just sent again."""
        old_local_id = str(msg.get("_local_id") or "")
        # The row goes under both ids: a send WhatsApp itself reported as
        # failed (ack -1) already carries its real id in key.id, and removing
        # only the local one left the failed row focused and offering this
        # action again, so each press sent another copy.
        old_ids = {i for i in (old_local_id, str((msg.get("key") or {}).get("id") or "")) if i}
        if old_local_id:
            # Harmless no-op on message_queue's side — an unconfirmed send
            # has already left its queue by definition — but still clears
            # this row's own tracking entries the same way a dismiss would.
            self.main_window.message_queue.cancel(old_local_id)
            self._outgoing_virtual_messages.pop(old_local_id, None)
        if old_ids:
            self.remove_messages_by_id(old_ids, focus_previous=True)

    def _send_row_again(self, msg: dict, row: dict, pending):
        """Put a new pending row (*row*: its type, body and resend data) in the
        place of *msg* and queue *pending*, whose ids the row takes."""
        self._drop_resent_row(msg)
        local_id, remote_jid = pending.local_id, pending.jid
        virtual_msg = {
            "_local_pending": True,
            "_local_id":      local_id,
            "key": {
                "id":       local_id,
                "fromMe":   True,
                "remoteJid": remote_jid,
            },
            "messageTimestamp": pending_send_timestamp(
                time.time(), self._sorted_messages),
            "pushName":         "",
            **row,
        }
        self._clear_empty_placeholder()
        self._sorted_messages.append(virtual_msg)
        append_message_row(self, self._render_message_line(virtual_msg))
        last = message_row_count(self) - 1   # the row just sent, not the typing row
        if last >= 0:
            self.messages_list.EnsureVisible(last)

        self.main_window.message_queue.enqueue(pending)

        self._register_virtual_msg(virtual_msg)
        self.main_window._schedule_set_chats()
        wx.CallAfter(self.main_window.output, self.main_window.i18n.t("resend_started"),
                     interrupt=True)

    def _on_cancel_edit(self, event=None):
        """Leave edit mode without saving."""
        self._editing_message_id    = None
        self._editing_is_caption    = False
        # Edit mode seeds these from the message being edited (see
        # _on_menu_edit_message) — drop them again, or the next ordinary message
        # typed into the field would inherit the edited message's mentions.
        self._pending_mentions.clear()
        self._pending_mention_display_names.clear()
        self._hide_mention_suggestions()
        self._rebuild_mention_pills()
        self.message_field.SetValue("")
        # The emoticon undo belonged to the text just discarded.
        self._emoticon_undo = None
        self._emoticon_undone = None
        self._cancel_edit_btn.Hide()
        self.conversation_panel.Layout()
        self.message_field.SetFocus()

    def _compose_label(self) -> str:
        """"Type a message to <chat>": the field's label out of reply mode."""
        i18n     = self.main_window.i18n
        jid      = self.conversation.get("remoteJid", "") if self.conversation else ""
        is_group = jid.endswith("@g.us")
        if getattr(self, "_send_block", None):
            return self._message_label_text(jid, self.conversation, self.conversation_name)
        label = (
            i18n.t("type_message_group") if is_group else i18n.t("type_message")
        )
        if self.conversation_name:
            label = f"{label} {self.conversation_name}"
        return label

    def _on_cancel_reply(self, event=None):
        """Leave reply mode without sending."""
        self._leave_reply_mode()
        self._focus_composer()

    def _leave_reply_mode(self):
        """Forget the message being replied to, leaving the focus where it is."""
        self._quoted_message = None
        set_shortcut_label(self, self.message_label, 'messages.ID_ALT_FOCUS_FIELD',
                           self._compose_label())
        self._remove_quote_btn.Hide()
        self.conversation_panel.Layout()
