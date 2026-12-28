"""Member tags: the short text each member of a group writes about themselves,
shown beside their name. The rules that need no window; the requests are in
main_window/member_tags.py and the window in ui/dialogs/member_tags_tab.py.

Which texts are accepted is decided by the engine (WhatsApp Web's own function
on WPPConnect), never here: the client only repeats the reason it gives.
"""
import unicodedata

#: The longest tag WhatsApp takes, for the field that writes it.
MAX_LENGTH = 30

#: Why a change did not happen -> what the user is told.
FAILURE_KEYS = {
    "invalid_tag": "member_tag_invalid",
    "not_in_group": "member_tag_not_in_group",
    "unconfirmed": "member_tag_unconfirmed",
}


def failure_key(reason: str) -> str:
    return FAILURE_KEYS.get(reason, "member_tag_failed")


def _address(jid) -> str:
    return str(jid or "").replace("@c.us", "@s.whatsapp.net")


def tags_by_address(response) -> dict:
    """{address: tag} from the route's answer. Each member is under both the
    @lid and the number, because each engine's participant list uses one."""
    found = {}
    rows = response.get("tags") if isinstance(response, dict) else None
    for row in rows or ():
        if not isinstance(row, dict) or not isinstance(row.get("tag"), str) or not row["tag"].strip():
            continue
        for address in (_address(row.get("id")), _address(row.get("phone"))):
            if address:
                found[address] = row["tag"].strip()
    return found


def tag_of(tags: dict, jid: str, lid_to_phone: dict) -> str:
    """The tag of the participant *jid*, "" when they have none."""
    address = _address(jid)
    return tags.get(address) or tags.get(_address(lid_to_phone.get(address))) or ""


def with_tag(tags: dict, jid: str, tag: str, lid_to_phone: dict) -> dict:
    """*tags* with the participant *jid*'s changed ("" removes it), under both
    addresses: tag_of() would find the old one by the other."""
    address = _address(jid)
    both = {address, _address(lid_to_phone.get(address))} - {""}
    kept = {who: text for who, text in tags.items() if who not in both}
    return {**kept, **dict.fromkeys(both, tag)} if tag else kept


def typed_tag(text) -> str:
    """What the user typed as it is sent: one line, without spare spaces, and
    each accent joined to its letter (WhatsApp refuses a loose one)."""
    return unicodedata.normalize("NFC", " ".join(str(text or "").split()))


def outcome_key(old: str, new: str) -> str:
    """The confirmation of a change that worked."""
    if new == old:
        return "member_tag_unchanged"
    return "member_tag_saved" if new else "member_tag_removed"
