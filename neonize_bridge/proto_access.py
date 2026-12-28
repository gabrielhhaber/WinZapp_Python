"""Reading the objects whatsmeow hands over: a JID as text, a protobuf field's
presence. No dependency on neonize or on the server; tested in
test_proto_access.py."""


def jid_text(jid) -> str:
    """neonize JID -> 'user@server' ('' if there is none, or it is empty)."""
    if jid is None or not getattr(jid, "User", ""):
        return ""
    return f"{jid.User}@{jid.Server}"


def has_field(msg, field) -> bool:
    """Did the message field (sub-protobuf) come filled in the event?"""
    if msg is None:
        return False
    try:
        return bool(msg.HasField(field))
    except (AttributeError, ValueError):
        return getattr(msg, field, None) is not None
