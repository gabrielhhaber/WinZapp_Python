"""What became of a message that was sent, as one word.

The one decision behind the status text of a row (_map_status() in
ui/conversation_panel/message_rendering.py) and the ticks the WhatsApp-style
layout draws (ui/wa_views/), so that the two can never disagree. No wx, no
catalog.
"""

from core.revoked_record import is_revoked_record

#: Catalog key of each stage.
STAGE_KEYS = {
    "pending": "status_pending",
    "failed": "status_failed",
    "unconfirmed": "status_unconfirmed",
    "delete_pending": "status_delete_pending",
    "delete_requested": "status_delete_requested",
    "sent": "status_sent",
    "delivered": "status_delivered",
    "read": "status_read",
    "played": "status_played",
}


def message_stage(msg, receipts_meaningless=lambda: False) -> str:
    """A key of STAGE_KEYS, or "" when there is nothing to say.

    *receipts_meaningless* is asked for the chat the message is shown in: the
    "Me" chat has no second person to deliver to, so only pending and failed
    mean anything there (issue #95). It is a call because it costs a lookup the
    first answers do not need."""
    # A delete for everyone that was asked for and not confirmed by the revoke
    # coming back: the content is still here, and saying so is the honest word.
    delete = msg.get("_delete_requested")
    if delete and not is_revoked_record(msg):
        return "delete_pending" if delete == "pending" else "delete_requested"
    # Locally-queued messages have their own pending status.
    if msg.get("_local_pending"):
        return "pending"
    if msg.get("_send_failed"):
        return "failed"
    # Send timed out: we never learned whether WhatsApp accepted it, and it
    # is deliberately not retried (retrying an ambiguous send is what used to
    # deliver dozens of duplicates at once). Saying "sent" here would be a
    # guess, and the wrong one often enough to matter.
    if msg.get("_send_unconfirmed"):
        return "unconfirmed"

    statuses = []
    latest = ""          # newest entry of MessageUpdate — the current verdict
    updates = msg.get("MessageUpdate")
    if isinstance(updates, list):
        for update in updates:
            if isinstance(update, dict):
                stage = str(update.get("status") or "").upper()
                statuses.append(stage)
                if stage:
                    latest = stage

    # Fallback: status directly on the message (2=sent, 3=delivered, 4=read, 5=played)
    root_status = msg.get("status")
    if root_status is not None:
        statuses.append(str(root_status).upper())

    # Fallback: ack directly on the message (WPPConnect: 1=sent, 2=delivered, 3=read, 4=played)
    root_ack = msg.get("ack")
    if root_ack is not None:
        statuses.append(str({1: 2, 2: 3, 3: 4, 4: 5}.get(root_ack, root_ack)).upper())

    # "Sent"/"Delivered"/"Read"/"Played" are never a real receipt in the "Me"
    # chat, only a stale ack WPPConnect still happens to report.
    self_chat = receipts_meaningless()
    if not self_chat and any("PLAYED" in s or s == "5" for s in statuses):
        return "played"

    if not (msg.get("key") or {}).get("fromMe", False):
        return ""        # received messages only show a status if they were played

    # A negative status is WhatsApp telling us the send failed (ACK.FAILED
    # and the more specific -2..-7 variants). Only the newest verdict counts:
    # a message can legitimately be acked as sent and *then* reported as
    # failed, and the checks below would otherwise still call it "sent"
    # because they scan for any positive status anywhere in the history.
    if latest.startswith("-") or str(msg.get("status", "")).startswith("-"):
        return "failed"
    if self_chat:
        return ""
    if any("READ" in s or s == "4" for s in statuses):
        return "read"
    if any("DELIVERED" in s or "DELIVERY_ACK" in s or s == "3" for s in statuses):
        return "delivered"
    if any("SENT" in s or "ACK" in s or s == "2" for s in statuses):
        return "sent"
    return ""
