"""Deleting messages: one flow for one message and for a selection.

`_delete_messages()` is the only code that decides and carries out a delete.
Its callers (the Delete key, the context menu, the starred messages window,
a mass selection) hand it the messages; the rules are in
`core.message_delete_policy`, the dialog in `delete_dialog`. Deleting a whole
chat, clearing its history, removing a local attachment, a status or a
transcription are other operations and do not come through here.
"""

import logging
import threading

import wx

from app_paths import data_path
from core.message_delete_policy import (
    DeleteContext, DeleteKind, plan_delete, still_valid_for)
from core.phone_delete import has_phone_copy
from core.revoke_outcome import RevokeOutcome, as_outcome
from core.revoked_record import is_revoked_record
from ui.conversation_panel.delete_dialog import DeleteDecision, show_delete_dialog
from ui.conversation_panel.delete_dialog_keys import delete_needs_dialog
from ui.conversation_panel.media_paths import discard_local_media_cache
from ui.dialogs.confirmation_prefs import CONFIRM_DELETE_MESSAGE, confirmation_enabled


class DeleteFlowMixin:

    def _delete_context(self) -> DeleteContext:
        """What is true of the open conversation, read once per delete."""
        conv_jid = self.conversation.get("remoteJid", "") if self.conversation else ""
        main = self.main_window
        is_group = conv_jid.endswith("@g.us")
        return DeleteContext(
            is_self_chat=bool(conv_jid) and main._is_self_jid(conv_jid),
            is_group=is_group,
            am_admin=is_group and bool(main._am_group_admin(self.conversation)),
            revoking=frozenset(self._pending_revokes()),
        )

    def _delete_messages(self, msgs) -> bool:
        """Ask and delete *msgs*; True when something was deleted or cancelled.

        The rules are read once for the whole set, and again after the dialog:
        it runs its own event loop, in which a message may be sent, taken back,
        or lose the right to be deleted for everyone. What the user confirmed
        is carried out only if it still applies, never as something else."""
        msgs = [m for m in msgs if isinstance(m, dict) and not self._is_separator(m)]
        # A caller may hold a record the list no longer has (a menu opened
        # before the list changed): only what is in the list now is deleted.
        index = self._live_index()
        msgs = [m for m in (self._live_record(m, index) for m in msgs) if m is not None]
        if not msgs or getattr(self, "_delete_in_progress", False):
            return False
        self._delete_in_progress = True
        try:
            plan = plan_delete(msgs, self._delete_context())
            if not delete_needs_dialog(
                plan.can_choose_scope,
                confirmation_enabled(self.main_window, CONFIRM_DELETE_MESSAGE),
            ):
                decision = DeleteDecision(True, False, self._delete_media_default())
            else:
                decision = show_delete_dialog(
                    self, self.main_window.i18n, plan, msgs, self._delete_media_default())
            if not decision.confirmed:
                return False
            # "For everyone" only counts when the dialog offered it.
            everyone = decision.for_everyone and plan.can_choose_scope
            # The messages are the same records, changed in place by the events
            # the dialog's event loop handled. Drop those that are gone.
            index = self._live_index()
            msgs = [m for m in (self._live_record(m, index) for m in msgs) if m is not None]
            after = plan_delete(msgs, self._delete_context())
            if not msgs or len(msgs) != plan.count or not still_valid_for(
                    everyone, plan, after):
                self.main_window.output(
                    self.main_window.i18n.t("delete_changed_meanwhile"), interrupt=True)
                return False
            self._carry_out_delete(msgs, after, decision)
            return True
        finally:
            self._delete_in_progress = False

    def _live_index(self):
        """Objects and ids of the rows now in the list, built once per delete."""
        objs, ids = set(), {}
        for m in self._sorted_messages:
            if isinstance(m, dict):
                objs.add(id(m))
                for i in ((m.get("key") or {}).get("id"), m.get("_local_id")):
                    if i:
                        ids.setdefault(i, m)
        return objs, ids

    def _live_record(self, msg, index=None):
        """*msg* as the list holds it now, or None when it is gone. The list may
        have been rebuilt while the dialog was open; a pending message swaps its
        local id for the real one in place, so either id finds it."""
        objs, ids = index or self._live_index()
        if id(msg) in objs:
            return msg
        for i in ((msg.get("key") or {}).get("id"), msg.get("_local_id")):
            if i and i in ids:
                return ids[i]
        return None

    def _carry_out_delete(self, msgs, plan, decision):
        everyone = decision.for_everyone and plan.can_choose_scope
        revokes, locals_ = [], []
        for msg, kind in zip(msgs, plan.kinds):
            if kind in (DeleteKind.CANCEL_SENDING, DeleteKind.DISCARD_UNSENT):
                self._cancel_unsent_message(msg, kind)
            elif everyone:
                revokes.append(msg)
            else:
                locals_.append(msg)
        # Only what goes "for me" leaves the list now. A message asked to be
        # taken back for everyone stays with its content, marked as requested,
        # and turns into "message deleted" only when the revoke comes back
        # (MainWindow._apply_remote_revoke): never on the request alone.
        ids = {(m.get("key") or {}).get("id", "") for m in locals_} - {""}
        # A "for everyone" still waiting for its answer is cancelled by a later
        # "for me" on the same message: its confirmation must not write the
        # message back.
        pending = self._pending_revokes()
        pending.difference_update(ids)
        pending.update((m.get("key") or {}).get("id") for m in revokes)
        pending.discard(None)
        for m in revokes:
            m["_delete_requested"] = "pending"
        if revokes:
            self._refresh_message_rows_by_ids(
                {(m.get("key") or {}).get("id") for m in revokes} - {None})
        if ids:
            self.remove_messages_by_id(ids, focus_previous=True)
        for m in locals_:
            if not (m.get("key") or {}).get("id"):
                self._remove_keyless_row(m)
        if revokes or ids:
            targets = [(m, dict(m.get("key") or {}), self._delete_target_jid(m.get("key") or {}))
                       for m in revokes + locals_ if (m.get("key") or {}).get("id")]
            kept_on_phone = {id(m): has_phone_copy(m) for m in locals_}
            threading.Thread(
                target=self._send_delete_requests,
                args=(targets, {id(m) for m in revokes}, kept_on_phone,
                      decision.delete_media, plan.count > 1),
                daemon=True, name="delete_flow-requests").start()
        elif plan.count > 1:
            self.main_window.output(self.main_window.i18n.t("success_delete"), interrupt=True)

    def _pending_revokes(self) -> set:
        """Ids of messages whose "for everyone" has been sent and not answered."""
        if getattr(self, "_revokes_awaiting_answer", None) is None:
            self._revokes_awaiting_answer = set()
        return self._revokes_awaiting_answer

    def _finish_revoke(self, msg: dict, jid: str, outcome):
        """The answer to a revoke, on the window's thread. A message the user
        removed here meanwhile (a later "for me") is left alone.

        An accepted request is only "requested": the message keeps its content
        and shows that a delete was requested, until the revoke itself comes
        back as an event or in a sync (MainWindow._apply_remote_revoke), which
        is what confirms it. A refused or unanswered request leaves the message
        exactly as it was."""
        msg_id = (msg.get("key") or {}).get("id")
        still_wanted = msg_id in self._pending_revokes()
        self._pending_revokes().discard(msg_id)
        if not still_wanted or is_revoked_record(msg):
            return
        if as_outcome(outcome) is RevokeOutcome.ACCEPTED:
            msg["_delete_requested"] = "sent"
            # Only the live record is written back: a stale copy (the row left
            # the list or was rebuilt meanwhile) would bring old content back.
            if self._live_record(msg) is msg:
                self._persist_message_local_flag(jid, msg)
        else:
            msg.pop("_delete_requested", None)
        self._refresh_message_rows_by_ids({msg_id})

    def _remove_keyless_row(self, msg: dict):
        """A record without an id cannot be found by id, and the database never
        stores one (it would collide with every other id-less record), so it
        lives only in memory: remove it by identity from every list that holds
        it and keep the unread separator and the paging offset in step."""
        for i, row in enumerate(self._sorted_messages):
            if row is msg:
                self._sorted_messages.pop(i)
                self.messages_list.DeleteItem(i)
                count = self.messages_list.GetItemCount()
                if count:
                    near = min(max(i - 1, 0), count - 1)
                    self.messages_list.Select(near)
                    self.messages_list.Focus(near)
                    self.messages_list.EnsureVisible(near)
                if getattr(self, "_unread_sep_idx", -1) >= 0 and i < self._unread_sep_idx:
                    self._unread_sep_idx -= 1
                break
        everything = getattr(self, "_all_sorted_messages", [])
        for i, row in enumerate(everything):
            if row is msg:
                everything.pop(i)
                if i < getattr(self, "_messages_offset", 0):
                    self._messages_offset -= 1
                break
        records = ((getattr(self, "conversation", None) or {}).get("messages", {})
                   .get("messages", {}))
        if isinstance(records.get("records"), list):
            records["records"] = [r for r in records["records"] if r is not msg]

    def _send_delete_requests(self, targets, revoke_ids, has_copy, delete_media,
                              announce_success=False):
        """Background thread: one request per message, one report at the end."""
        main = self.main_window
        sent = refused = unknown = failed_local = 0
        for msg, key, jid in targets:
            is_revoke = id(msg) in revoke_ids
            if not jid:
                if is_revoke:
                    refused += 1
                    wx.CallAfter(self._finish_revoke, msg, jid, RevokeOutcome.REFUSED)
                else:
                    failed_local += has_copy.get(id(msg), False)
                continue
            try:
                if is_revoke:
                    ok = main.delete_message_for_everyone(jid, key, delete_media=delete_media)
                else:
                    ok = main.delete_message_for_me(jid, key, delete_media=delete_media)
            except Exception:
                logging.exception("[conversations] delete request failed")
                ok = RevokeOutcome.UNKNOWN if is_revoke else False
            if is_revoke:
                outcome = as_outcome(ok)
                if outcome is RevokeOutcome.ACCEPTED:
                    sent += 1
                elif outcome is RevokeOutcome.REFUSED:
                    refused += 1
                else:
                    unknown += 1
                wx.CallAfter(self._finish_revoke, msg, jid, outcome)
            elif not ok:
                failed_local += has_copy.get(id(msg), False)
        wx.CallAfter(self._report_delete_outcome, sent, refused, failed_local,
                     announce_success, unknown)

    def _report_delete_outcome(self, sent: int, refused: int, failed_local: int,
                               announce_success: bool = True, unknown: int = 0):
        """Say what really happened, never an unconditional success.

        For "everyone" the words are those of the request: sent, refused, or not
        known, because only the revoke coming back confirms it. A single local
        delete that went through says nothing (the row leaving is the answer);
        a selection says so once."""
        i18n = self.main_window.i18n
        revokes = sent + refused + unknown
        if refused or unknown:
            if revokes == 1 and refused:
                wx.MessageBox(i18n.t("delete_for_everyone_failed"), i18n.t("delete_message"),
                              wx.OK | wx.ICON_WARNING)
            elif revokes == 1:
                self.main_window.output(i18n.t("delete_request_unknown"), interrupt=True)
            else:
                wx.MessageBox(
                    i18n.t("delete_everyone_summary").format(
                        sent=sent, refused=refused, unknown=unknown),
                    i18n.t("delete_message"), wx.OK | wx.ICON_WARNING)
        elif sent == 1:
            self.main_window.output(i18n.t("delete_request_sent"), interrupt=True)
        elif sent:
            self.main_window.output(
                i18n.t("delete_requests_sent").format(count=sent), interrupt=True)
        if failed_local:
            self._announce_phone_delete_failed(failed_local)
        elif not revokes and announce_success:
            self.main_window.output(i18n.t("success_delete"), interrupt=True)

    def _cancel_unsent_message(self, msg: dict, kind: DeleteKind):
        """Cancel a message that is still being sent, or drop the record of a
        send that already ended without a WhatsApp message."""
        local_id = str(msg.get("_local_id") or "")
        # A recorded voice note still held by the incremental noise-reduction
        # machinery was never handed to the send queue: no worker owns it and
        # no echo can arrive for it, so the row and record are simply removed.
        # revoke() is atomic with the send thread's transfer under the
        # controller's lock: when it wins here, that thread never enqueues.
        controller = getattr(self.main_window, "_incremental_controller", None)
        if kind is DeleteKind.CANCEL_SENDING and controller is not None \
                and controller.revoke(local_id):
            self.remove_messages_by_id({local_id}, focus_previous=True)
            self._outgoing_virtual_messages.pop(local_id, None)
            self._media_upload_progress.pop(local_id, None)
            self._upload_stages_seen.pop(local_id, None)
            self._media_transfer_started.discard(local_id)
            self._hide_media_transfer_gauge()
            discard_local_media_cache(
                data_path("voice_messages"), data_path("media"), local_id)
            return
        # An unconfirmed send shares this path but not the wait for an echo: its
        # send already finished and reported (see _cancel_pending_message).
        self._cancel_pending_message(
            msg, local_id, hold_for_echo=kind is DeleteKind.CANCEL_SENDING)

    def _delete_media_default(self) -> bool:
        """How the box starts: Settings > Interface, on unless turned off.

        On is WhatsApp Web's own default and what WinZapp always did: until
        the box existed the file was removed from the phone on every delete,
        with no way to keep it."""
        return bool(self.main_window.settings.get("user_interface", {}).get(
            "delete_media_from_phone", True
        ))

    def _on_menu_delete_message(self, index: int):
        """Delete the message at *index*: the common flow (delete_flow.py)."""
        if 0 <= index < len(self._sorted_messages):
            self._delete_messages([self._sorted_messages[index]])

    def _delete_target_jid(self, msg_key: dict) -> str:
        """The chat a delete has to be addressed at.

        Normally that is the message's own key.remoteJid, and the open
        conversation is only a fallback for a record that somehow has none.
        The "Me" chat is the exception, for the same reason
        _receipts_are_meaningless() reads the chat rather than the key: it
        holds records whose key still carries the raw self-chat artifact JID
        ("<my digits>@g.us"), because _redirect_self_chat_artifact() files
        such a message under my_jid and deduplicate_chats()'s Pass 0a merges
        an already-stored phantom chat's records into it, and neither
        rewrites the key. Handing that JID to delete_message_for_me() builds
        phone="<my digits>@g.us", isGroup=True — a chat that does not exist
        server-side — so the delete silently does nothing and the message
        comes back on the next resync, which is issue #73's original symptom
        in the one chat this whole path exists for.

        Deliberately narrow: only the self-chat overrides the key, so a
        group or 1:1 delete resolves exactly as it always did.
        """
        conv_jid = self.conversation.get("remoteJid", "") if self.conversation else ""
        if conv_jid and self.main_window._is_self_jid(conv_jid):
            return conv_jid
        return msg_key.get("remoteJid", "") or conv_jid

    def _announce_phone_delete_failed(self, count: int):
        """Say that *count* messages left WinZapp but may still be on the phone."""
        i18n = self.main_window.i18n
        if count == 1:
            text = i18n.t("delete_for_me_failed")
        else:
            text = i18n.t("delete_for_me_bulk_failed").format(count=count)
        self.main_window.output(text, interrupt=False)
