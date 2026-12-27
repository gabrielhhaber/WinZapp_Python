"""Cancelling a message that is still being sent (part of the delete flow).

`_cancel_pending_message()` is what `delete_flow` calls for a message that is
queued or in flight: it stops the send, or keeps the record until the echo of
a message already handed over arrives and then revokes it.
"""

import logging


from app_paths import data_path
from ui.conversation_panel.media_paths import discard_local_media_cache


class PendingCancelMixin:
    def _cancel_pending_message(self, msg: dict, pending_local_id: str,
                                hold_for_echo: bool = True):
        """Delete a message that is still pending — the delete-while-sending path.

        ``hold_for_echo=False`` is for a send that is already OVER: an
        unconfirmed one (_send_unconfirmed), where the worker finished and
        reported long ago. cancel() returns False for it — not because a worker
        still owns the message, but because it is no longer in the queue at all
        — so without this flag it would take the hold-for-echo tail below and
        be stashed waiting for an outcome report that has already happened and
        will never come again. The record would sit in the chat forever:
        invisible (_is_displayable_message and _counts_as_last_message both
        refuse _cancelled_awaiting_id), re-persisted on every save, and holding
        a slot in _cancelled_pending_messages. Nor can the echo matcher claim
        it, since that only considers _local_pending records and an unconfirmed
        one has that False.

        There is no WhatsApp message ID to revoke yet, so whichever scope the
        delete dialog had selected, this cancels the queued/in-flight send and
        applies a local deletion; asking the API for "everyone" here can only
        fail.

        When cancel() reports the send was stopped for good that is the whole
        story. When it does not — a worker already owns the message — the row
        still goes, but the *record* deliberately stays behind, marked
        _cancelled_awaiting_id and still _local_pending. That record is what
        on_new_message()'s by-type echo matching binds the echo to: the echo
        carries no correlation ID, so with this message's record gone the
        matcher would hand its WhatsApp ID to the next unrelated pending send of
        the same type, and no amount of registering IDs afterwards fixes that —
        the echo can (and routinely does) arrive before the send call has even
        returned. _counts_as_last_message() ignores the marker, so the chat list
        does not show a message the user just deleted, and the record is dropped
        or resolved for real the moment the queue reports the outcome (see
        discard_cancelled_message()/complete_cancelled_message_delivery()).
        """
        stopped = self.main_window.message_queue.cancel(pending_local_id)
        tracked = self._outgoing_virtual_messages.pop(pending_local_id, None)
        self._media_upload_progress.pop(pending_local_id, None)
        self._upload_stages_seen.pop(pending_local_id, None)
        self._media_transfer_started.discard(pending_local_id)
        self._hide_media_transfer_gauge()
        record = tracked or msg
        chat = self.main_window.get_chat(record.get("key", {}).get("remoteJid", ""))
        position = self._record_position(chat, pending_local_id)
        # cancel() only stops the queue from ever sending it — the pending
        # bubble itself (key.id == pending_local_id for a virtual message)
        # stays in the list until removed here, as every other delete does.
        self.remove_messages_by_id({pending_local_id}, focus_previous=True)
        if stopped:
            # Nothing was sent and nothing will be: the pre-cached copies
            # (voice_messages/<local_id>.msv, media/<local_id>.wzmedia) belong to
            # a message that no longer exists anywhere, and no later rename can
            # ever claim them.
            discard_local_media_cache(
                data_path("voice_messages"), data_path("media"), pending_local_id
            )
            return
        if not hold_for_echo:
            # The send already ran to completion and its outcome was already
            # reported; there is nothing left to wait for. Same disposal as the
            # stopped-for-good branch above.
            discard_local_media_cache(
                data_path("voice_messages"), data_path("media"), pending_local_id
            )
            return
        logging.info(
            "[conversations] %s was already being sent when it was cancelled — "
            "holding its record until the queue reports the outcome",
            pending_local_id,
        )
        record["_cancelled_awaiting_id"] = True
        self._remember_cancelled_pending(pending_local_id, record)
        if chat is None or position < 0:
            return
        # Back into the chat's records, at the position it had: on_new_message()
        # matches an echo to the FIRST pending record of its type, and records
        # are in send order, so appending this one at the end would hand its echo
        # to a message sent after it — the very swap this record exists to
        # prevent. Deliberately NOT back into the DB: remove_messages_by_id()
        # just deleted the stored copy, and leaving it deleted is the safer of
        # the two states to be caught in if the app dies inside this window — a
        # message that is gone rather than one stuck "sending" forever.
        #
        # The window is not fully closable in memory-only terms, and that is
        # accepted: if the echo claims this record before the outcome is known,
        # on_new_message() persists it as an ordinary sent message — marker and
        # all — so an app killed between that echo and the end of the revoke
        # leaves one stored record that both _counts_as_last_message() and
        # _is_displayable_message() refuse, i.e. invisible, with the chat
        # preview falling back to an older message. Both outcomes below fix the
        # stored copy (deleted on a successful revoke, rewritten clean on a
        # failed one); only being killed inside those few seconds does not.
        records = (
            chat.setdefault("messages", {})
                .setdefault("messages", {})
                .setdefault("records", [])
        )
        if not any(r.get("_local_id") == pending_local_id for r in records):
            records.insert(min(position, len(records)), record)

    @staticmethod
    def _record_position(chat: dict, local_id: str) -> int:
        """Index of a pending message inside its chat's records, or -1."""
        if not chat:
            return -1
        records = chat.get("messages", {}).get("messages", {}).get("records", [])
        for i, r in enumerate(records):
            if r.get("_local_id") == local_id:
                return i
        return -1
