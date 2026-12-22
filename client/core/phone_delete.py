"""Which failed "delete for me" leaves the message on the phone.

"Delete for me" takes the row out of WinZapp at once, before WhatsApp answers.
When the request fails, the message is still on the phone and only the user can
do something about it, so they have to be told.
"""

from core.call_log import is_call_log


def has_phone_copy(message) -> bool:
    """False for a row that never was a message on WhatsApp: a group notice or
    a call record, a send that failed or still carries its local id, an
    imported message. Their request cannot succeed and nothing stays behind."""
    if not isinstance(message, dict):
        return False
    if message.get("messageType") == "groupNotification" or is_call_log(message):
        return False
    if message.get("_send_failed") or message.get("_imported_local"):
        return False
    message_id = str((message.get("key") or {}).get("id") or "")
    return bool(message_id) and "-" not in message_id
