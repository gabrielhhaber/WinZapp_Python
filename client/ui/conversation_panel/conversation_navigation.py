"""ConversationNavigationMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

Moved verbatim out of ui/conversations.py. Methods run with ``self`` bound to
the ConversationsPanel instance, so every attribute set in
ConversationsPanel.__init__/init_UI is available here.
"""

from ui.conversation_panel.closed_release import schedule_release_of_closed_messages
from core.ordered_db_writes import hide_pending_deletes, pending_snapshot
from core.pending_delete_reads import extra_rows
from core.meta_ai import is_meta_ai_jid
from core.page_size import messages_page_size
from ui.shortcut_bindings import set_shortcut_label
import logging
import threading
import wx
from core.conversation_view import ARCHIVED, LOCKED
from core.group_membership import BLOCK_ADMINS_ONLY, BLOCK_LEFT, send_block_reason
from ui.conversation_panel.typing_row import message_row_count
from ui.conversation_panel.chat_list_selection import is_inside
from main_window.typing_feedback import resume_typing_sound
from core.utils import (
    db_fetch_limit,
    effective_unread_count,
    is_phone_like,
)
from core.transcription import stored as stored_transcription

# Order of the chat-filter radio buttons (conv_filter_* labels).
CONVERSATION_FILTERS = ('all', 'unread', 'groups', 'individual')


class ConversationNavigationMixin:
    """Opening, focusing, closing and restoring a conversation; composer
    permissions and the chat-list search filter.
    """

    # ── Conversations list events ───────────────────────────────────────────

    def _on_conversation_focused(self, event):
        idx = event.GetIndex()
        if 0 <= idx < len(self.chats_list):
            chat = self.chats_list[idx]
            jid = chat.get("remoteJid", "")
            # Onde o usuario parou na lista, que nao e a mesma coisa que qual
            # conversa esta aberta: dava para mover o foco ate a Conversa 2 sem
            # abri-la, ir para as mensagens da Conversa 1 com Alt+2 e voltar com
            # Alt+1 na Conversa 1, porque _restore_conversation_selection() so
            # sabia de _last_open_jid. Vale tambem para o Esc/Ctrl+W.
            if jid:
                self._last_list_focus_jid = jid
            if jid and jid in self.selected_chats:
                self.selection_sound.play()

    def on_conversation_selected(self, event):
        self.on_conversation_selected_by_index(event.GetIndex())

    def on_conversation_selected_by_index(self, index):
        try:
            chat = self.chats_list[index]
        except Exception:
            return
        if self._open_community_in_panel(chat):
            return
        try:
            self.navigate_to_conversation(chat)
        except Exception:
            return

    def _open_community_in_panel(self, chat) -> bool:
        """A community opened from the chat list shows its groups in the
        Communities panel instead of its own chat, unless Settings >
        Interface > Chats turns that off. True when it went there."""
        mw = self.main_window
        if not mw.settings.get("user_interface", {}).get("open_communities_in_panel", True):
            return False
        from core.communities import is_community_chat
        panel = getattr(mw, "communities_panel", None)
        known = [community.jid for community in getattr(panel, "_communities", None) or ()]
        if not is_community_chat(chat, known):
            return False
        jid = chat.get("remoteJid") or chat.get("id")
        if isinstance(jid, dict):
            jid = jid.get("_serialized")
        from main_window.content_panels import show_communities
        return show_communities(mw, select=jid) is not None

    def _stop_typing_for_current_conversation(self):
        """Stop typing/recording status for the currently open conversation, if active."""
        if self._is_typing and self.conversation is not None:
            jid = self.conversation.get("remoteJid", "")
            if jid and not jid.endswith("@newsletter"):
                self.main_window.send_typing_status(jid, False, jid.endswith("@g.us"))
            self._is_typing = False
        if self._is_recording and self.conversation is not None:
            jid = self.conversation.get("remoteJid", "")
            if jid and not jid.endswith("@newsletter"):
                self.main_window.send_recording_status(jid, False, jid.endswith("@g.us"))

    def _conversation_note_text(self, name: str, is_group: bool) -> str:
        """Subtitle for the conversation-data button. A one-to-one chat whose
        name is still just a phone number gets it labelled as such, so the
        screen reader announces "Telefone: <number>" rather than reading bare
        digits as if they were a contact name."""
        if not is_group and is_phone_like(name):
            return f"{self.main_window.i18n.t('phone_label')}: {name}"
        return name

    def _message_label_text(self, jid: str, conversation: dict, name: str) -> str:
        """What the composer's label reads: either why the field cannot be
        written to, or who the message is going to.

        Shared by navigate_to_conversation() (opening a chat) and
        update_conversation_name() (a rename landing on the open one) so the
        two cannot drift — they used to carry separate copies of this switch.
        """
        i18n = self.main_window.i18n
        if jid.endswith("@newsletter") and not self._channel_admin(jid):
            return i18n.t("channel_read_only")
        is_group = jid.endswith("@g.us")
        reason = self._send_block_reason(jid, conversation)
        if reason == BLOCK_LEFT:
            return i18n.t("group_send_blocked_left")
        if reason == BLOCK_ADMINS_ONLY:
            return i18n.t("group_admins_only")
        return f"{i18n.t('type_message_group') if is_group else i18n.t('type_message')} {name}"

    def _send_block_reason(self, jid: str, conversation: dict):
        """Why a group takes nothing from this user (core/group_membership):
        they left it, or only admins may send. None for everything else."""
        if not jid.endswith("@g.us"):
            return None
        window = self.main_window
        return send_block_reason(
            window._is_group_left(jid), window._is_group_send_restricted(conversation))

    def _set_send_notice(self, reason) -> None:
        """Show the reason a chat takes no message as the focusable label and
        hide the message field, or put the field back. The field is hidden,
        not made read-only: a read-only edit box is still announced as an edit
        box and the notice is not something to type into."""
        self._send_block = reason
        self.message_label.set_notice_active(bool(reason))
        if reason:
            self.message_field.Disable()
            self.message_field.Hide()
        else:
            self.message_field.Show()
            self.message_field.Enable()

    def _refuse_when_send_blocked(self) -> bool:
        """True (and says why) when the open chat takes no message from this
        user: nothing that would write into it (a reply, a quote) may start."""
        if not getattr(self, "_send_block", None):
            return False
        conversation = self.conversation or {}
        self.main_window.output(self._message_label_text(
            conversation.get("remoteJid", ""), conversation, self.conversation_name))
        return True

    def _focus_composer(self) -> None:
        """Focus where the user writes: the message field, or the notice that
        says why they cannot."""
        if getattr(self, "_send_block", None):
            self.message_label.SetFocus()
        else:
            self.message_field.SetFocus()

    def _apply_composer_permissions(self, jid: str, conversation: dict):
        """Enable/disable the composer controls according to what *jid* allows.

        Three cases: a channel the user does not administer (nothing can be
        posted at all), a group with "only admins can send messages" on where
        the user isn't an admin, and everything else. A channel's owner and
        admins post text there, as on WhatsApp Web (channel_conversation.py
        knows the role); voice notes and attachments stay off there.  Kept out of navigate_to_conversation() so it can be
        tested without a live wx panel — the emoji button used to be the one
        control this switch forgot, staying clickable in a group the user
        cannot post in and inserting text into a read-only field.
        """
        channel_admin = jid.endswith("@newsletter") and self._channel_admin(jid)
        is_channel = jid.endswith("@newsletter") and not channel_admin
        block = None if is_channel else self._send_block_reason(jid, conversation)
        self._set_send_notice(block)
        if is_channel:
            self.message_field.Enable()
            self.message_field.SetEditable(True)
            self.message_field.Disable()
            self.send_message_btn.Disable()
            self.record_voice_message_btn.Disable()
            if hasattr(self, "_record_voice_system_btn"):
                self._record_voice_system_btn.Disable()
            self._add_attachment_btn.Disable()
            self._emoji_btn.Disable()
        elif block:
            # The field is hidden and the label, focusable while it carries a
            # notice (send_notice.SendNotice), says why: reachable by Tab and
            # the Alt+D accelerator, read as text and not as an edit box.
            # Disable() on the field alone would drop the reason from the tab
            # order and leave a screen-reader user in a chat they cannot post
            # in with nothing announcing why. Sending/attaching/recording would
            # just be refused by WhatsApp, so those stay disabled.
            self.send_message_btn.Disable()
            self.record_voice_message_btn.Disable()
            if hasattr(self, "_record_voice_system_btn"):
                self._record_voice_system_btn.Disable()
            self._add_attachment_btn.Disable()
            self._emoji_btn.Disable()
        else:
            self.message_field.Enable()
            self.message_field.SetEditable(True)
            self.send_message_btn.Enable()
            self.record_voice_message_btn.Enable()
            if hasattr(self, "_record_voice_system_btn"):
                self._record_voice_system_btn.Enable()
            self._add_attachment_btn.Enable()
            self._emoji_btn.Enable()
            if channel_admin:
                # Text only: WinZapp sends no voice note or file to a channel.
                self.record_voice_message_btn.Disable()
                if hasattr(self, "_record_voice_system_btn"):
                    self._record_voice_system_btn.Disable()
                self._add_attachment_btn.Disable()

        if hasattr(self, "_sync_writing_help_button"):
            self._sync_writing_help_button()

    def refresh_composer_permissions(self, jid: str, transition: bool = True):
        if not self.conversation or self.conversation.get("remoteJid") != jid:
            return

        conversation = self.main_window.chats.get(jid) or self.conversation
        was_blocked = getattr(self, "_send_block", None)
        field_had_focus = self.message_field.HasFocus()
        self._apply_composer_permissions(jid, conversation)
        # Deliberately not re-syncing the call button here: whether a chat can
        # be called depends only on its JID kind, which cannot change while the
        # conversation stays open. The two places that DO open a conversation
        # sync it; a live permission refresh only has to touch the composer.
        set_shortcut_label(self, self.message_label, 'messages.ID_ALT_FOCUS_FIELD',
            self._message_label_text(jid, conversation, self.conversation_name)
        )
        self.conversation_panel.Layout()
        reason = getattr(self, "_send_block", None)
        if reason and not was_blocked:
            # One message, the notice itself: with the focus on the field it
            # moves there and the screen reader reads the notice; elsewhere
            # it is said once. Opening a chat says nothing (``transition`` is
            # False): the notice is what the focus lands on.
            if field_had_focus:
                self.message_label.SetFocus()
            elif transition:
                self.main_window.output(self.message_label.GetLabel())

    def update_conversation_name(self, jid: str, new_name: str):
        """Apply a group rename to the conversation currently on screen.

        A no-op unless *jid* is the open conversation: a rename anywhere else
        only has to reach the chat list, which main.py already schedules
        separately (_schedule_set_chats). Called via wx.CallAfter from
        MainWindow's two group-rename paths, so this runs on the UI thread.
        """
        if not self.conversation or self.conversation.get("remoteJid") != jid:
            return

        self.conversation_name = new_name
        is_group = jid.endswith("@g.us")
        self._conv_data_btn.SetNote(self._conversation_note_text(new_name, is_group))
        set_shortcut_label(self, self.message_label, 'messages.ID_ALT_FOCUS_FIELD',
            self._message_label_text(jid, self.main_window.chats.get(jid, {}), new_name)
        )
        self.conversation_panel.Layout()

    def _load_conversation_page_from_db(self, conversation):
        """Replace *conversation*'s records with its newest page from the database.

        A method of its own, and not lines inside navigate_to_conversation(),
        only so the carry-over below can be tested: navigate_to_conversation()
        cannot run against a stub, and a call with its two arguments swapped
        reads exactly like the right one.
        """
        _conv_jid = conversation.get("remoteJid", "")
        if not _conv_jid:
            return
        configured_limit = messages_page_size(self.main_window.settings)
        unread_count = int(conversation.get("unreadCount") or 0)
        limit = db_fetch_limit(configured_limit, unread_count)
        # Far enough back to still hold the message "continue where you left
        # off" returns to (reading_position.py).
        limit = self._reading_resume_fetch_limit(limit, unread_count)
        # One database call, not two: each waits behind a sync's writes on
        # the single connection, on the UI thread. The page is read and what
        # a server event queued for deletion is dropped from it, so it can
        # not bring a deleted message back (ordered_db_writes.py). The page
        # reads that many rows more, or a large delete would leave it empty.
        queued = pending_snapshot(self.main_window)
        db_msgs, total = self.main_window.db.get_messages_page(
            _conv_jid, limit=limit + extra_rows(queued, _conv_jid))
        db_msgs = hide_pending_deletes(queued, _conv_jid, db_msgs)[:limit]
        db_msgs.reverse()
        # The stored copy can be a moment behind a transcription just
        # saved or deleted — MainWindow.store_message_transcription()
        # writes it on a background executor — and these records are
        # about to replace the ones that already have it.
        stored_transcription.carry_over_transcriptions(
            db_msgs,
            ((conversation.get("messages") or {}).get("messages") or {}).get("records") or [],
        )
        if "messages" not in conversation:
            conversation["messages"] = {}
        conversation["messages"]["messages"] = {
            "total": total,
            "pages": 1,
            "currentPage": 1,
            "records": db_msgs
        }

    def _open_focus_target(self) -> str:
        """Where opening a conversation puts keyboard focus: "messages_list" or
        "message_field". Settings > User Interface > "focus_on_open" — the
        messages list when it is "unread_or_last", and also whenever the
        message field cannot take input (a read-only group, say). One rule for
        a conversation being opened and for one that was already open."""
        setting = self.main_window.settings.get("user_interface", {}).get(
            "focus_on_open", "message_field")
        if setting == "unread_or_last" or not self.message_field.IsEnabled():
            return "messages_list"
        return "message_field"

    def _focus_already_open_conversation(self):
        """Apply "focus_on_open" to a conversation that is already on screen:
        the message field, or the messages list on the unread separator when
        there is one and on the last message otherwise — the row a fresh open
        would have selected. With "continue where you left off"
        (reading_position.py), the message row the list is already on."""
        if self._open_focus_target() == "message_field":
            self._focus_composer()
            return
        count = message_row_count(self)
        if count > 0:
            sep = self._unread_sep_idx
            # A separator the user already moved past stays on screen but no
            # longer anchors anything: a fresh open would find nothing unread.
            if getattr(self, "_sep_anchors_read_position", False):
                sep = -1
            target = sep if 0 <= sep < count else count - 1
            # "Continue where you left off": the row the user is already on.
            resume = self._reading_resume_row_for_open_conversation()
            if 0 <= resume < count:
                target = resume
            self.messages_list.Focus(target)
            self.messages_list.Select(target)
            self.messages_list.EnsureVisible(target)
        self.messages_list.SetFocus()

    def navigate_to_conversation(self, conversation, *, origin=None,
                                 take_focus=True, focus_message_id=""):
        """Open `conversation`. `origin` is the panel it belongs to (MAIN,
        ARCHIVED or LOCKED); left out, it follows resolve_origin().
        `focus_message_id`: end on that message instead of where Settings puts
        focus on opening (a notification's message; message_locate.py)."""
        self._set_message_focus_request(
            conversation.get("remoteJid", ""), focus_message_id if take_focus else "")
        # Whatever the virtual buffer's chat keys had chosen is overtaken.
        getattr(self.main_window, "_virtual_buffer_forget_pending", lambda: None)()
        self._begin_conversation_visit(conversation, origin)
        if self.conversation is not None and self.conversation.get("remoteJid") == conversation.get("remoteJid"):
            self.conversation = conversation
            self._sync_voice_call_button(conversation.get("remoteJid", ""))
            # It may have been hidden behind another panel and is being opened
            # from this one now.
            self.conversation_panel.Show()
            self.conversation_panel.Layout()
            self.Layout()
            # Conversation already open: nothing to reload, but choosing it in
            # the list is still "opening" it, so the same "focar ao abrir"
            # setting decides where focus goes (it used to be the message
            # field unconditionally, and ignored take_focus).
            if take_focus:
                wx.CallAfter(self._focus_after_open, self._focus_already_open_conversation)
            self._begin_pinned_messages_visit(reset_history=False)
            wx.CallAfter(self._load_pinned_messages, announce=take_focus)
            self._start_contact_presence()
            # someone still typing there starts the sound again
            wx.CallAfter(resume_typing_sound, self.main_window)
            return
        # Record that the user actually looked at this conversation. It is the
        # gate on asking the *phone* for its older history: every such request
        # notifies the phone, so it is spent on chats the user opens rather
        # than on every chat in the account. See _note_conversation_opened().
        try:
            self.main_window._note_conversation_opened(
                conversation.get("remoteJid") or "")
        except Exception:
            logging.exception("[conversations] could not record the open (non-fatal)")
        # Before anything below resets the list: the row the conversation
        # being left was on (reading_position.py), and the one this opening
        # returns to.
        self._remember_reading_position()
        self._arm_reading_resume(conversation.get("remoteJid") or "")
        self._stop_typing_for_current_conversation()
        # The field's text stays with the conversation it was typed in
        # (message_drafts.py): kept now, before the mentions and the
        # attachment panel below are reset; put back once the new one is set.
        self._stash_message_draft()
        if hasattr(self, "close_ai_media"):
            self.close_ai_media()
        self._cancel_active_recording()
        self._cancel_dictation()
        # Leaving the conversation invalidates any pending auto-chain timers —
        # they captured a target_msg from THIS conversation's list and would
        # otherwise start stale audio (possibly in the wrong chat) later.
        self._cancel_pending_chain_timers()
        # Audio keeps playing across conversation switches.  Save the current
        # position so it can be restored if the same message is played again
        # after a different audio has taken over and closed the stream.
        if self._current_audio_id is not None and self._audio_stream is not None:
            try:
                _ctrl = self._audio_tempo_ctrl if self._audio_tempo_ctrl is not None else self._audio_stream
                pos   = _ctrl.get_position()
                total = _ctrl.get_length()
                if 0 < pos < total:
                    self._audio_positions[self._current_audio_id] = pos
            except Exception:
                pass
        self._hide_audio_controls()
        # Leaving the chat: its activated sticker no longer owns the
        # controls, or the timer would show them beside the next chat's rows.
        self._audio_controls_anchor_id = None
        self._hide_inline_poll()
        self._hide_all_media_controls()
        self._hide_media_transfer_gauge()
        self._hide_attachment_panel()
        self._unread_sep_idx = -1  # reset separator for new conversation
        self._sep_anchors_read_position = False
        # _msg_bookmarks is intentionally NOT reset here — bookmarks now span
        # conversations (see the declaration in __init__). _msg_temp_bookmarks
        # is the opposite: scoped to one conversation, so switching away from
        # it is exactly when it must go.
        self._msg_temp_bookmarks.clear()
        # Same for the message selection: activating another chat's row goes
        # straight here without ever closing, so without this the selection
        # leaks into the conversation being opened (issue #99).
        self.selected_messages.clear()
        self._first_unread_msg_id = None
        self._first_unread_count = 0
        self._unread_sep_marked_read = False
        self._quoted_message = None
        self._reaction_map   = {}
        self._is_loading_more = False
        self._prepend_chain = None
        self._prepend_steps_pending = False
        self._independent_row_keys = {}
        self._reset_expanded_window()
        # Reset mention state for the new conversation
        self._pending_mentions.clear()
        self._pending_mention_display_names.clear()
        self._group_participants_cache = []
        self._group_call_blocked_jid = ""
        self._hide_mention_suggestions()
        if hasattr(self, "_pending_mentions_panel"):
            self._rebuild_mention_pills()
        # Reset search state
        self._search_results    = []
        self._search_result_idx = -1
        if hasattr(self, "_search_panel") and self._search_panel.IsShown():
            self._search_panel.Hide()
            self._search_open_btn.Show()
            self._search_field.SetValue("")
        self.conversation = conversation
        self._restore_message_draft()
        self._begin_pinned_messages_visit()

        # Load up to 200 messages from local DB when opening conversation to support fast startup
        try:
            self._load_conversation_page_from_db(conversation)
            self.main_window.refresh_old_sticker_packs(
                conversation.get("remoteJid", ""),
                ((conversation.get("messages") or {}).get("messages") or {}).get("records"))
            if is_meta_ai_jid(conversation.get("remoteJid", "")):
                # Spoken replies stored before WinZapp kept their audio.
                self.main_window._refresh_spoken_replies(conversation["remoteJid"])
        except Exception as e:
            logging.error(f"[navigate_to_conversation] Failed to load messages from DB: {e}")

        pending_rows = [
            row for row in self._outgoing_virtual_messages.values()
            if row.get("key", {}).get("remoteJid") == conversation.get("remoteJid", "")
            and row.get("_local_pending")
        ]
        records = conversation.setdefault("messages", {}).setdefault("messages", {}).setdefault("records", [])
        known_local_ids = {row.get("_local_id") for row in records}
        records.extend(row for row in pending_rows if row.get("_local_id") not in known_local_ids)

        _conv_jid = conversation.get("remoteJid", "")
        switching_chat = bool(self._last_open_jid and self._last_open_jid != _conv_jid)
        self._last_open_jid = _conv_jid
        self.conversation_name = self.main_window.chat_display_name(conversation)
        jid      = conversation.get("remoteJid", "")
        is_group = jid.endswith("@g.us")
        i18n     = self.main_window.i18n

        # Update conversation-data button
        self._conv_data_btn.SetLabel(
            i18n.t("group_data") if is_group else i18n.t("conversation_data")
        )
        self._conv_data_btn.SetNote(
            self._conversation_note_text(self.conversation_name, is_group)
        )

        self._apply_composer_permissions(jid, conversation)
        self._sync_voice_call_button(jid)
        set_shortcut_label(self, self.message_label, 'messages.ID_ALT_FOCUS_FIELD',
            self._message_label_text(jid, conversation, self.conversation_name)
        )
            
        if hasattr(self, "_remove_quote_btn"):
            self._remove_quote_btn.Hide()
        self.conversation_panel.Show()
        self.Layout()
        # Snapshot before the background thread zeros unreadCount on the same dict
        self._pending_open_unread = effective_unread_count(conversation)
        # mark_conversation_as_read() finishes its synchronous part (zero the
        # count, wx.CallAfter the chat-list row's text update) almost
        # instantly — starting the thread here raced against the focus
        # CallAfter scheduled at the bottom of this method and routinely won,
        # so NVDA announced the chat-list row's text changing to "read"
        # before announcing the newly focused messages list/message field
        # from opening the conversation. Starting it from the SAME
        # wx.CallAfter queue as the focus change, scheduled further down,
        # guarantees FIFO order instead of leaving it to thread-timing luck.
        # Background: fetch profile/last-seen and update button note
        self._start_contact_presence()
        # someone still typing there (the chat left and opened again) starts
        # the sound again: no new presence comes for an unchanged state
        wx.CallAfter(resume_typing_sound, self.main_window)
        if is_group:
            threading.Thread(
                target=self._fetch_and_update_profile,
                args=(conversation, self._contact_presence_visit),
                daemon=True, name="conversation_navigation-fetch_and_update_profile",
            ).start()
        # Subscribe to presence events for this contact so last-seen and typing
        # indicators arrive via onpresencechanged Socket.IO events.
        self.main_window.subscribe_presence(jid)
        # Which chats are with a business, and whether this account is one:
        # read in the background, at most once in a while (main_window/commerce.py).
        self.main_window.refresh_commerce_account()
        # Background: cache group participants for @mention suggestions
        if is_group:
            threading.Thread(
                target=self._fetch_group_participants,
                args=(jid,),
                daemon=True, name="conversation_navigation-fetch_group_participants",
            ).start()
        self._clear_chat_search_on_open()
        try:
            self.populate_messages(switching_chat=switching_chat)
        finally:
            self._disarm_reading_resume()
        self._sync_pending_document_gauge()
        self._backfill_reactions_for_open_conversation()

        # Re-show audio controls only if the playing audio message is focused.
        if (self._current_audio_id is not None
                and self._audio_conv_jid == jid
                and self._audio_stream is not None
                and self._focused_msg_id() == self._current_audio_id):
            self._show_audio_controls()
            self.audio_speed_btn.SetLabel(
                self._format_speed(self._audio_speed_steps[self._audio_speed_index])
            )


        # Move keyboard focus based on user preference.
        # Deferred via wx.CallAfter so this is the last item in the event
        # queue — prevents add_chats_to_ui (which may have been scheduled
        # earlier by restore_window on a notification click) from scheduling
        # its own lst.SetFocus and stealing focus away from the conversation.
        focus_setting = self.main_window.settings.get("user_interface", {}).get("focus_on_open", "message_field")
        logging.info(
            "[navigate_to_conversation] scheduling focus: setting=%r jid=%s",
            focus_setting, jid,
        )

        def _do_focus_messages_list():
            try:
                self.messages_list.SetFocus()
                logging.info(
                    "[navigate_to_conversation] messages_list.SetFocus() ran, "
                    "FindFocus()=%r messages_list=%r",
                    wx.Window.FindFocus(), self.messages_list,
                )
            except Exception:
                logging.exception("[navigate_to_conversation] messages_list.SetFocus() raised")

        def _do_focus_message_field():
            try:
                self._focus_composer()
                logging.info(
                    "[navigate_to_conversation] composer focus ran, "
                    "FindFocus()=%r message_field=%r",
                    wx.Window.FindFocus(), self.message_field,
                )
            except Exception:
                logging.exception("[navigate_to_conversation] message_field.SetFocus() raised")

        if take_focus and focus_message_id:
            # This opening marks the chat read itself (_start_mark_as_read
            # below): the focus on the notified message, which can sit below
            # the unread separator, must not start a second mark-as-read.
            self._unread_sep_marked_read = True
        if not take_focus:
            pass
        elif self._open_focus_target() == "messages_list":
            wx.CallAfter(self._focus_after_open, _do_focus_messages_list)
        else:
            wx.CallAfter(self._focus_after_open, _do_focus_message_field)

        # Queued after the focus CallAfter above so it always runs later on
        # the event loop — see this method's comment where the thread start
        # used to live, right after _pending_open_unread was snapshotted.
        def _start_mark_as_read():
            threading.Thread(
                target=self.main_window.mark_conversation_as_read,
                args=(jid,),
                daemon=True, name="conversation_navigation-mark_conversation_as_read",
            ).start()
        wx.CallAfter(_start_mark_as_read)
        wx.CallAfter(self._update_summary_button)
        wx.CallAfter(self._load_pinned_messages, announce=take_focus)

    def _clear_chat_search_on_open(self):
        """Opening a conversation ends the chat search, unless the user asked
        to keep it (Settings > User Interface, off by default).

        Kept, the list stays filtered behind the open conversation, so Esc
        lands back on the results — _restore_conversation_selection() finds
        the chat in whatever the list holds — instead of on the full list,
        where someone working through several results had to type the search
        again for each one. The archived list has always kept its search.
        """
        if not self.search_field.GetValue().strip():
            return
        if self.main_window.settings.get("user_interface", {}).get(
                "keep_search_after_open", False):
            return
        self.search_field.Clear()

    def on_search_query_changed(self, event):
        # Route through add_chats_to_ui so the active filter and proper sort
        # order are both respected (add_chats_to_ui reads search_field itself).
        self.main_window.add_chats_to_ui()

    def _on_filter_changed(self, event):
        """Update the active conversation filter and rebuild the list."""
        sel = self._filter_radio.GetSelection()
        self._conv_filter = CONVERSATION_FILTERS[sel] if 0 <= sel < len(CONVERSATION_FILTERS) else 'all'
        self.main_window.add_chats_to_ui()
        # Selecting a filter option leaves keyboard focus on the radio box —
        # the list itself gets rebuilt but nothing ever moves focus/selection
        # there, so the user had no way to tell what (if anything) the new
        # filter actually matched without tabbing over manually. Only the
        # list's own item focus/selection is updated here, NOT keyboard focus
        # (no SetFocus()) — moving keyboard focus away from the radio box cut
        # off NVDA mid-announcement of the option that was just selected.
        lst = self.conversations_list
        if self.chats_list:
            lst.Focus(0)
            lst.Select(0)
            lst.EnsureVisible(0)

    def _on_accel_conversation_filter(self, filter_key):
        """Alt+Shift+A/U/G/I: pick a chat filter without moving keyboard focus."""
        index = CONVERSATION_FILTERS.index(filter_key)
        self._filter_radio.SetSelection(index)
        self._on_filter_changed(None)
        self.main_window.speak_output.output(self._filter_radio.GetString(index))

    def _on_accel_focus_conversation_filter(self, event):
        """Alt+Shift+F: move focus to the chat filter radio buttons."""
        self._filter_radio.SetFocus()

    def on_ctrl_f(self, event):
        self.search_field.SetFocus()

    def _on_search_field_key_down(self, event):
        """Down arrow in the search field moves focus to the first conversation."""
        if event.GetKeyCode() == wx.WXK_DOWN:
            self._search_debouncer.flush()
            lst = self.conversations_list
            if lst.GetItemCount() > 0:
                lst.SetFocus()
                lst.Focus(0)
                lst.Select(0)
            return
        if event.GetKeyCode() == wx.WXK_ESCAPE and self._clear_chat_list_filters():
            return
        event.Skip()

    def _on_search_field_enter(self, event):
        """Reveal the hidden locked-chats entry when its search code matches."""
        if self.main_window.try_reveal_locked_chats(self.search_field.GetValue()):
            return
        # Preserve the TextCtrl's ordinary Enter behaviour for every normal
        # conversation search; only a matching secret code is consumed.
        event.Skip()

    def _close_conversation_core(self) -> "tuple[bool, str]":
        """Stop typing/recording indicators and clear the open-conversation
        state. Returns (closed, closed_jid): closed is False when the
        mention-suggestions popup was showing (that press is handled by
        just dismissing the popup — the conversation itself is left open).

        Shared by close_conversation() (Esc — also restores focus to
        whichever list the conversation was opened from) and
        close_conversation_for_panel_switch() (used when the user
        navigates to an entirely different top-level panel, e.g. Status —
        that panel sets its own focus right after, so it must NOT queue
        close_conversation()'s focus-restoration CallAfters, which would
        otherwise steal focus back to the conversations list a moment
        later).
        """
        if hasattr(self, "_mention_panel") and self._mention_panel.IsShown():
            self._hide_mention_suggestions()
            self.message_field.SetFocus()
            return False, ""
        self._remember_reading_position()
        self._stop_contact_presence()
        self._stop_group_call_watch()
        # Before the composer is reset below (message_drafts.py).
        self._stash_message_draft()
        if hasattr(self, "close_ai_media"):
            self.close_ai_media()
        self._stop_typing_for_current_conversation()
        self._cancel_active_recording()
        cancel_dictation = getattr(self, "_cancel_dictation", None)
        if cancel_dictation is not None:
            cancel_dictation()
        summary_button = getattr(self, "_summary_btn", None)
        if summary_button is not None:
            summary_button.Hide()
        self._hide_audio_controls()
        self._hide_all_media_controls()
        self._hide_media_transfer_gauge()
        self._hide_attachment_panel()
        # Clear any active edit state
        if self._editing_message_id is not None:
            self._on_cancel_edit()
        if self._quoted_message is not None:
            self._on_cancel_reply()
        # Clear search state
        self._search_results    = []
        self._search_result_idx = -1
        if hasattr(self, "_search_panel") and self._search_panel.IsShown():
            self._search_panel.Hide()
            self._search_open_btn.Show()
            self._search_field.SetValue("")
        # _msg_bookmarks is intentionally NOT reset here — see __init__.
        # _msg_temp_bookmarks is, for the same reason spelled out there.
        self._msg_temp_bookmarks.clear()
        # The message selection is scoped to the conversation that was open:
        # leaving it behind made a reopened conversation come back with rows
        # still selected (issue #99). Unconditional — a user who unticked the
        # Esc option would otherwise still hit that.
        self.selected_messages.clear()
        self._prepend_chain = None
        self._prepend_steps_pending = False
        self._independent_row_keys = {}
        self._reset_expanded_window()
        closed_jid = self._last_open_jid
        self.conversation = None
        self._conversation_origin = None
        self._voice_call_btn.Hide()
        self.conversation_panel.Hide()
        self.Layout()
        schedule_release_of_closed_messages(self, closed_jid)
        return True, closed_jid

    def _on_ctrl_w_conversation(self, event=None):
        """Ctrl+W in the open conversation: the user's own close, so a
        channel opened from the Channels window goes back to it."""
        self.close_conversation(event, from_user=True)

    def _on_escape_conversation(self, event):
        """First Esc clears an active message selection instead of closing
        (issue #99); the next one closes as it always did.

        Deliberately a separate handler rather than a check inside
        close_conversation(): that method is also called programmatically and
        from other commands (Ctrl+W, the panel switch), and teaching it to
        refuse to close would break every one of them. Scoped to the message
        selection only — a chat-list selection must not change what Esc does
        inside a conversation.
        """
        # The mention-suggestions popup keeps winning Esc: it is an overlay
        # right in front of the user, and _close_conversation_core() already
        # answers that press by just dismissing it (and leaving the
        # conversation open).
        mention_open = (hasattr(self, "_mention_panel")
                        and self._mention_panel.IsShown())
        if not mention_open and self._escape_clears_selection_enabled() and self.selected_messages:
            cleared = list(self.selected_messages)
            self.selected_messages.clear()
            # Pass the ids just cleared: their rows still carry the
            # " selecionado" marker and are what needs re-rendering.
            self._refresh_message_rows_by_ids(cleared)
            self.main_window.output(
                self._selection_mode_announcement(
                    self.main_window.i18n.t("all_unselected"), True, False),
                interrupt=True)
            return
        if not mention_open and self._clear_message_search_on_escape():
            return
        self.close_conversation(event, from_user=True)

    def _focus_in_conversation_area(self) -> bool:
        return is_inside(wx.Window.FindFocus(), self.conversation_panel)

    def _on_panel_char_hook(self, event):
        """Esc from any control of the chat-list side of the panel (filter
        radio buttons, search field, buttons, list) clears the search and the
        filters. The Esc accelerator lives on conversation_panel, so it never
        sees those controls; and inside the conversation (whose own hook and
        accelerator close it or clear the message selection) this stays out."""
        if self._focus_in_conversation_area():
            event.Skip()
            return
        self._on_chat_list_char_hook(event)

    def close_conversation(self, event=None, from_user=False):
        """Closes the open conversation. *from_user*: Esc or Ctrl+W (the close
        menu item); every other caller closes it for WinZapp's own reasons
        (a full resync, an account switch, the chat archived or deleted)."""
        origin = getattr(self, "_conversation_origin", None)
        closed, closed_jid = self._close_conversation_core()
        if not closed:
            return  # _close_conversation_core() only handled the mention popup
        mw = self.main_window
        # A channel opened from the Channels panel goes back to it, when the
        # user closed it: a resync or an archive used to pop the window up.
        from ui.dialogs.channels import channel_closed, forget_channel_return
        if not from_user:
            forget_channel_return(mw)
        elif channel_closed(mw, closed_jid):
            return
        # Esc returns to the list the conversation was opened from, whatever
        # the chat is (an archived chat found through the main search box
        # belongs to the main list). The archived and locked lists sit
        # hidden behind this panel while their conversation is open.
        if (origin == LOCKED and closed_jid
                and getattr(mw, "_chat_lock_unlocked", False)
                and hasattr(mw, "locked_conversations_panel")):
            wx.CallAfter(self._restore_to_locked_list, closed_jid)
        elif (origin == ARCHIVED and closed_jid
                and hasattr(mw, "archived_conversations_panel")):
            wx.CallAfter(self._restore_to_archived_list, closed_jid)
        else:
            # Defer focus restoration so it runs after the accelerator event is
            # fully processed — calling SetFocus() synchronously inside an EVT_MENU
            # handler can be overridden by wx's post-event focus management on Win32.
            wx.CallAfter(self._restore_conversation_selection)

    def close_conversation_for_panel_switch(self):
        """Same cleanup as close_conversation() but without its focus-
        restoration side effects — see _close_conversation_core()."""
        self._close_conversation_core()

    def _restore_conversation_selection(self):
        """Select, focus and give keyboard focus back to where the user last
        was in the chat list.

        That position is ``_last_list_focus_jid`` — the row the focus actually
        sat on — and only falls back to ``_last_open_jid`` when that row is
        gone from the list (deleted, archived, filtered out) or was never
        recorded. Restoring the OPEN conversation instead was the whole of
        issue #91: moving to another chat without opening it, going to the
        messages with Alt+2 and coming back with Alt+1 (or closing the
        conversation with Esc/Ctrl+W) dropped the user back on the open chat
        every time, losing wherever they had navigated to.
        """
        lst = self.conversations_list
        target = 0
        for candidate in (self._last_list_focus_jid, self._last_open_jid):
            if not candidate:
                continue
            found = -1
            for i, chat in enumerate(self.chats_list):
                if chat.get("remoteJid") == candidate:
                    found = i
                    break
            if found >= 0:
                target = found
                break
        if self.chats_list:
            lst.Focus(target)
            lst.Select(target)
            lst.EnsureVisible(target)
        lst.SetFocus()

    def _restore_to_archived_list(self, jid: str):
        """Switch back to the archived conversations list and re-select `jid`."""
        mw = self.main_window
        # Undo the conversations_list/label Hide() from
        # ArchivedConversationsPanel.on_conversation_selected() so this panel
        # is back to its normal split-view state the next time it is shown
        # from the regular "Conversations" nav item.
        self.conversations_label.Show()
        self.conversations_list.Show()
        self.Hide()
        mw.archived_conversations_panel.Show()
        mw.content_panel.Layout()
        arch = mw.archived_conversations_panel
        lst = arch.conversations_list
        target = 0
        for i, chat in enumerate(arch.chats_list):
            if chat.get("remoteJid") == jid:
                target = i
                break
        if arch.chats_list:
            lst.Focus(target)
            lst.Select(target)
            lst.EnsureVisible(target)
        lst.SetFocus()

    def _restore_to_locked_list(self, jid: str):
        """Switch back to the unlocked vault list and re-select ``jid``."""
        mw = self.main_window
        self.conversations_label.Show()
        self.conversations_list.Show()
        self.Hide()
        panel = mw.locked_conversations_panel
        chats, names = getattr(mw, "_locked_chat_rows", ([], []))
        panel.set_all_chats(chats, names)
        panel.Show()
        mw.content_panel.Layout()
        target = next((
            index for index, chat in enumerate(panel.chats_list)
            if chat.get("remoteJid", "") == jid
        ), 0)
        if panel.chats_list:
            panel.conversations_list.Focus(target)
            panel.conversations_list.Select(target)
            panel.conversations_list.EnsureVisible(target)
        panel.conversations_list.SetFocus()
