"""What the invitations received in a chat share: a channel's
(core/channel_invites.py) and a group's (core/group_invites.py).

Pure logic, no wx.
"""


def wid_text(value) -> str:
    """A channel's or a group's id as text: a Wid serializes as {_serialized}
    or {user, server}."""
    if isinstance(value, dict):
        serialized = value.get("_serialized")
        if isinstance(serialized, str) and serialized:
            return serialized
        user, server = value.get("user"), value.get("server")
        return f"{user}@{server}" if user and server else ""
    return value if isinstance(value, str) else ""


def expiration_field(value) -> dict:
    """{"inviteExpiration": when} when the invitation says when it ends, or {}."""
    try:
        expiration = int(value or 0)
    except (TypeError, ValueError):
        expiration = 0
    return {"inviteExpiration": expiration} if expiration else {}


def content_of(msg, invite_types) -> dict:
    """The invitation's fields of a client message of one of *invite_types*, or {}."""
    if not isinstance(msg, dict) or msg.get("messageType") not in invite_types:
        return {}
    body = (msg.get("message") or {}).get(msg["messageType"])
    return body if isinstance(body, dict) else {}


def with_caption(text, body) -> str:
    """The message list's text followed by the inviter's own words."""
    caption = (body.get("caption") or "").strip()
    return f"{text}. {caption}" if caption else text
