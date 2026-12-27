"""What a message that was taken back looks like.

WhatsApp replaces the message with a protocol message whose type is REVOKE;
the number 3 and the two spellings are the same thing from the two engines.
Every place that has to recognise it asks here.
"""

REVOKE_TYPES = (3, "REVOKE", "revoke")


def is_revoke_type(protocol_type) -> bool:
    return protocol_type in REVOKE_TYPES


def is_revoke_protocol(message_object) -> bool:
    """*message_object* is the record's inner "message" dict."""
    protocol = (message_object or {}).get("protocolMessage") or {}
    return is_revoke_type(protocol.get("type"))


def is_revoked_record(msg) -> bool:
    """True for the stored record a message becomes once it was taken back."""
    if not isinstance(msg, dict) or msg.get("messageType") != "protocolMessage":
        return False
    return is_revoke_protocol(msg.get("message"))
