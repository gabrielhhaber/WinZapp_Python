"""Group invitations received in a chat (the card a contact sends to ask you
into a group).

WhatsApp Web shows it as a card: the group's name, the inviter's words and a
button to join. WinZapp showed the chat with nothing in it (issue 1160). The
message arrives:

* from WPPConnect as wa-js serializes WhatsApp Web's model: type
  ``groups_v4_invite`` with ``inviteGrp``, ``inviteGrpName``, ``inviteCode``,
  ``inviteCodeExp`` and the inviter's words in ``caption`` (or ``body``);
* from the Neonize bridge in that same shape (neonize_bridge/msgmap.py).

Both become a message of the client's own type with
{groupJid, groupName, inviteCode, caption, inviteExpiration}. Enter on one
opens the join dialog, which previews the group and joins only when the user
presses the button; closing it declines. Sending an invitation is not offered.

Pure logic, no wx; tested in tests/test_group_invites.py.
"""

import re

GROUP_INVITE = "groupInviteMessage"
INVITE_TYPES = (GROUP_INVITE,)
WPP_TYPE = "groups_v4_invite"
_CODE = re.compile(r"[A-Za-z0-9]{10,64}")


def _jid(value) -> str:
    """A group id as text: a Wid serializes as {_serialized} or {user, server}."""
    if isinstance(value, dict):
        serialized = value.get("_serialized")
        if isinstance(serialized, str) and serialized:
            return serialized
        user, server = value.get("user"), value.get("server")
        return f"{user}@{server}" if user and server else ""
    return value if isinstance(value, str) else ""


def from_wpp(wpp_type, wpp_msg):
    """(client type, message content) of a WPPConnect group invitation, or None.

    An invitation with no usable code is still one: the row names the group,
    only Enter has nothing to open."""
    if wpp_type != WPP_TYPE or not isinstance(wpp_msg, dict):
        return None
    code = wpp_msg.get("inviteCode")
    caption = wpp_msg.get("caption") or wpp_msg.get("body") or ""
    content = {"groupJid": _jid(wpp_msg.get("inviteGrp")),
               "groupName": str(wpp_msg.get("inviteGrpName") or ""),
               "inviteCode": code if isinstance(code, str) and _CODE.fullmatch(code) else "",
               "caption": caption if isinstance(caption, str) else ""}
    try:
        expiration = int(wpp_msg.get("inviteCodeExp") or 0)
    except (TypeError, ValueError):
        expiration = 0
    if expiration:
        content["inviteExpiration"] = expiration
    return GROUP_INVITE, {GROUP_INVITE: content}


def content_of(msg) -> dict:
    """The invitation's fields of a client message, or {}."""
    if not isinstance(msg, dict) or msg.get("messageType") not in INVITE_TYPES:
        return {}
    body = (msg.get("message") or {}).get(msg["messageType"])
    return body if isinstance(body, dict) else {}


def link_of(msg) -> str:
    """The group link the invitation stands for, or "" with no usable code."""
    code = content_of(msg).get("inviteCode") or ""
    return f"https://chat.whatsapp.com/{code}" if _CODE.fullmatch(code) else ""


def row_text(i18n, msg) -> str:
    """The message list's text: the group and the inviter's words."""
    body = content_of(msg)
    name = (body.get("groupName") or "").strip() or i18n.t("unknown_group")
    text = i18n.t("group_invite_row").format(name=name)
    caption = (body.get("caption") or "").strip()
    return f"{text}. {caption}" if caption else text
