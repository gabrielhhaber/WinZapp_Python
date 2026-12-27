"""Whether this account is still a member of a group — pure rules.

A group the account left (from WinZapp, from the phone, or by being removed)
stays in the chat list with its history, and nothing in the open chat said it
could no longer be written to: the field stayed editable, the send went out
and WhatsApp refused it (HTTP 401 from the Neonize bridge), which WinZapp
shows as "Envio não confirmado". The state kept here is what the composer
reads to refuse the message before it is typed.
"""

# groupNotification subtypes that say who stopped / started being a member.
LEFT_NOTIF_SUBTYPES = frozenset({"remove", "leave"})
JOINED_NOTIF_SUBTYPES = frozenset({"add", "invite"})

# Why the composer of an open group cannot send, in the order they win.
BLOCK_LEFT = "left"
BLOCK_ADMINS_ONLY = "admins_only"


def membership_from_notification(subtype) -> "str | None":
    """\"left\" / \"joined\" for a notification subtype that changes who is in the
    group, None for the others (subject, promote, announce...)."""
    subtype = str(subtype or "").lower()
    if subtype in LEFT_NOTIF_SUBTYPES:
        return "left"
    if subtype in JOINED_NOTIF_SUBTYPES:
        return "joined"
    return None


def send_block_reason(left: bool, admins_only: bool) -> "str | None":
    """Why a group's composer cannot send: leaving wins over the
    \"only admins can send\" setting, because it holds for admins too."""
    if left:
        return BLOCK_LEFT
    if admins_only:
        return BLOCK_ADMINS_ONLY
    return None


def left_groups_from_metadata(raw) -> set:
    """The saved list back into a set; anything unreadable is an empty set
    (fail open: a lost list only means the next refusal marks the group again)."""
    if not isinstance(raw, (list, tuple, set)):
        return set()
    return {jid for jid in raw if isinstance(jid, str) and jid.endswith("@g.us")}


def left_groups_to_metadata(jids) -> list:
    return sorted(j for j in jids if isinstance(j, str) and j.endswith("@g.us"))
