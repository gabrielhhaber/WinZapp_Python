"""The name the user gives a chat with a WhatsApp bot (Meta AI and its personas).

A bot has no phone number to file a contact under and nothing to sync to the
phone's address book, so the new-contact dialog does not fit it. The chosen name
is stored as a local contact under the bot's own JID: every view already prefers
it, and a contact sync never replaces a saved name.
"""
from core import phone_contacts
from core.meta_ai import is_meta_ai_jid

RENAMED = "renamed"
RESTORED = "restored"
UNCHANGED = "unchanged"
INVALID = "invalid"


def can_rename(jid: str) -> bool:
    return is_meta_ai_jid(jid)


def overview_name(jid: str, shown: str, fetched: str) -> str:
    """The name Chat info reads. A renamed bot chat keeps the name the app
    shows: the server still answers with the original one."""
    if can_rename(jid):
        return shown or fetched
    return fetched or shown


def apply_name(mw, jid: str, text: str) -> str:
    """Give the bot chat *jid* the name *text*; blank returns the original one.

    "Invalid" is a name the app would not show (digits only, a phone number).
    """
    name = " ".join((text or "").split())
    custom = phone_contacts.user_saved(mw.contacts.get(mw._normalize_jid(jid)))
    if not name:
        if not custom:
            return UNCHANGED
        mw.remove_local_contact(jid)
        return RESTORED
    if mw._is_bad_contact_name(name):
        return INVALID
    mw.save_local_contact(jid, phone_contacts.local_entry(mw._normalize_jid(jid), name))
    return RENAMED
