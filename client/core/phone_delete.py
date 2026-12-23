"""Which failed "delete for me" leaves the message on the phone.

"Delete for me" takes the row out of WinZapp at once, before WhatsApp answers.
When the request fails, the message is still on the phone and only the user can
do something about it, so they have to be told.
"""


def has_phone_copy(message) -> bool:
    """False for a row with no message on the phone to delete: a group notice,
    a send that failed or still carries its local id, an imported message. A
    call record is a real message there, under the call id."""
    if not isinstance(message, dict):
        return False
    if message.get("messageType") == "groupNotification":
        return False
    if message.get("_send_failed") or message.get("_imported_local"):
        return False
    message_id = str((message.get("key") or {}).get("id") or "")
    return bool(message_id) and "-" not in message_id
