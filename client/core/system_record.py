"""Records WhatsApp itself wrote, not a person: group notices and call records.

One answer for the places that must not treat them as a person's message
(sender prefix, reply, forward, star, delete for everyone).
"""

from core.call_log import is_call_log


def is_system_record(msg) -> bool:
    if not isinstance(msg, dict):
        return False
    return msg.get("messageType") == "groupNotification" or is_call_log(msg)
