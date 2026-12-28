"""A missing quote is definite only with an explicit pre-send API verdict."""


def is_missing_quote_failure(message) -> bool:
    return isinstance(message, dict) and bool(
        message.get("_reply_quote_missing") and message.get("_send_failed")
    )


def quote_missing_before_send(response) -> bool:
    if response.status_code != 500:
        return False
    try:
        body = response.json()
    except (ValueError, TypeError):
        return False
    return (
        isinstance(body, dict)
        and body.get("status") == "error"
        and body.get("code") == "quoted_message_not_found"
        and body.get("stage") == "quote_resolution"
        and body.get("sendAttempted") is False
    )


def mark_missing_reply_quote(chats, local_id):
    """Keep the failed text in its own chat even after the panel moved away."""
    from core.unsent_rows import row_by_local_id
    found = row_by_local_id(chats, local_id)
    if found is not None:
        found[1].update(_local_pending=False, _send_failed=True, _reply_quote_missing=True)
    return found


#: What the composer held when a quoted reply was queued, kept on the row only
#: so a pre-send "quote missing" refusal can give the text back.
REPLY_DRAFT_KEYS = ("_reply_draft_text", "_reply_draft_mentions", "_reply_draft_mention_names")


def clear_reply_draft(record) -> None:
    """Drop the recovery copy once the reply was sent.

    Nothing reads it after that (the restore needs a missing-quote failure),
    and left on the row it is saved to messages.db with every sent reply: a
    second copy of the text and a JID-to-name map, forever.
    """
    if isinstance(record, dict):
        for key in REPLY_DRAFT_KEYS:
            record.pop(key, None)
        # The file an attachment was sent from (core/message_resend.py): only
        # "try sending again" reads it, and a delivered message has nothing
        # to send again. Kept, it is a local path (user and folder names) in
        # messages.db for every attachment ever sent.
        # The contact, poll or recording it would send again goes for the
        # same reason.
        from core.message_resend import RESEND_DATA_KEY, RESEND_PATH_KEY
        record.pop(RESEND_PATH_KEY, None)
        record.pop(RESEND_DATA_KEY, None)
