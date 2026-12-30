"""What is spoken when a call ends: why it ended, when WhatsApp says so.

Every place that ends a call asks here (the call in progress, one lost with the
connection, one that only rang), so the same end always has the same words. No wx.
"""

#: The most telling of the ends one call reports. Two layers of the bridge can
#: tell the same end, and the plain one ("ENDED") may come first.
_PLAIN_ENDS = frozenset({"", "ENDED"})
#: What the bridge adds when the person called is on another call.
BUSY = "busy"
CONNECTION_LOST = "CONNECTION_LOST"


def note_call_end(active: dict, state: str, reason: str = "") -> None:
    """Keeps in the call record *active* how the call ended."""
    if (active.get("end_state") or "") in _PLAIN_ENDS:
        active["end_state"] = str(state or "").upper()
        active["end_reason"] = str(reason or "").lower()


def forget_call_end(active: dict) -> None:
    """The call goes on after all: a later end is told by its own state."""
    active.pop("end_state", None)
    active.pop("end_reason", None)


def call_end_key(active: dict, connected: bool) -> str:
    """The catalog key of what the end of *active* says. *connected*: somebody
    was already talking, so the call cannot have been declined or missed."""
    state = active.get("end_state") or ""
    if active.get("hung_up"):
        return "voice_call_ended"            # the user ended it, and knows why
    if state == CONNECTION_LOST or (connected and state == "FAILED"):
        return "call_end_connection_lost"
    if connected or active.get("call_link"):
        return "voice_call_ended"
    if state == "FAILED":
        return "call_end_failed"
    if not active.get("outgoing"):
        # answered here a moment after another device
        return ("call_ring_answered_elsewhere" if state == "HANDLED_REMOTELY"
                else "voice_call_ended")
    if state in ("REJECTED", "NOT_ANSWERED"):
        if active.get("is_group"):
            return "call_end_group_no_answer"
        if state == "NOT_ANSWERED":
            return "call_end_no_answer"
        return "call_end_busy" if active.get("end_reason") == BUSY else "call_end_declined"
    return "voice_call_ended"


def call_end_message(i18n, active: dict, connected: bool) -> str:
    return i18n.t(call_end_key(active, connected)).format(name=_spoken_name(i18n, active))


def ring_end_key(details: dict, state: str) -> str:
    """The catalog key of what is said when a received call stops ringing without
    this user having touched it here: any end but another device's is a missed call."""
    state = str(state or "").upper()
    if state in ("HANDLED_REMOTELY", "REMOTE_CALL_IN_PROGRESS"):
        return "call_ring_answered_elsewhere"
    if state == "REJECTED":
        return "call_ring_declined_elsewhere"
    return "call_ring_missed_group" if details.get("is_group") else "call_ring_missed"


def ring_end_message(i18n, details: dict, state: str) -> str:
    return i18n.t(ring_end_key(details, state)).format(name=_spoken_name(i18n, details))


def _spoken_name(i18n, details: dict) -> str:
    """The name of the call's other side; never a JID, which some records hold
    in place of a name nobody knows."""
    name = str(details.get("name") or "")
    if name and "@" not in name:
        return name
    return i18n.t("unknown_group" if details.get("is_group") else "unknown_contact")
