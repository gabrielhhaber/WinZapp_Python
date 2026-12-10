"""Finding the people and chats that match what was typed (no wx).

Used by the "Search all conversations" window for its "Contacts and chats"
type, so a contact with whom no conversation exists yet (the case of New
chat's list) is found from the same place as the messages. The rules are the
ones of ui/dialogs/new_conversation.py: the contacts cache also holds group
participants and names learned from events, so only WhatsApp contacts, the
account's own card and contacts saved in WinZapp are listed; raw numbers and
binary names are never used as a label. Groups are listed too, which New chat
leaves out.

A chat the vault hides is never listed. Never log the query or a name.
"""
from dataclasses import dataclass

from core.utils import contact_dedup_key, format_number, normalize_for_search

#: the most rows a search returns
LIMIT = 200
_NOT_PEOPLE = ("@broadcast", "@newsletter")


@dataclass(frozen=True)
class Person:
    jid: str
    name: str
    chat: dict   # the chat when one exists, else None
    is_group: bool


def is_saved_contact(contact) -> bool:
    """Whether a contacts-cache entry is a contact, not a name learned in passing."""
    return (contact.get("isMyContact") is True
            or contact.get("isMe") is True
            or (contact.get("isSaved") is True and bool((contact.get("name") or "").strip())))


def find_people(mw, query, mode="nfd", is_hidden=lambda _jid: False, limit=LIMIT) -> list:
    """Chats (groups included) and saved contacts whose name or number holds
    every word of *query*, chats first, each person once, sorted by name."""
    words = normalize_for_search(query or "", mode).split()
    if not words:
        return []
    is_bad = getattr(mw, "_is_bad_contact_name", lambda name: not str(name).strip())

    def matches(name, jid):
        number = format_number(jid) if jid.endswith(("@s.whatsapp.net", "@c.us")) else ""
        text = normalize_for_search(f"{name} {number}", mode)
        return all(word in text for word in words)

    found, seen = [], set()
    # The same person under another address (the other Brazilian digit form,
    # the @lid) as a chat the vault hides is hidden too: listing it would
    # reveal the chat, and opening it would skip the PIN.
    for jid in list(mw.chats):
        if jid and not jid.endswith(("@g.us",) + _NOT_PEOPLE) and is_hidden(jid):
            seen.add(contact_dedup_key(mw, jid))
    for jid, chat in list(mw.chats.items()):
        if not jid or jid.endswith(_NOT_PEOPLE) or is_hidden(jid):
            continue
        try:
            name = mw.chat_display_name(chat)
        except Exception:
            continue
        if not name or is_bad(name) or not matches(name, jid):
            continue
        key = jid if jid.endswith("@g.us") else contact_dedup_key(mw, jid)
        if key not in seen:
            seen.add(key)
            found.append(Person(jid, name, chat, jid.endswith("@g.us")))
    for jid, contact in list(mw.contacts.items()):
        if not jid or jid.endswith(("@g.us",) + _NOT_PEOPLE) or is_hidden(jid):
            continue
        if not is_saved_contact(contact):
            continue
        key = contact_dedup_key(mw, jid)
        if (jid.endswith("@lid") and key == jid.split("@", 1)[0]) or key in seen:
            continue
        name = contact.get("name") or contact.get("pushName") or ""
        if not name or is_bad(name) or not matches(name, jid):
            continue
        seen.add(key)
        found.append(Person(jid, name, None, False))
    found.sort(key=lambda p: (p.chat is None, normalize_for_search(p.name, mode)))
    return found[:limit]
