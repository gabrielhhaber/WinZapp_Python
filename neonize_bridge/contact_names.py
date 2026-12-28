"""The name the account knows a contact by. A leaf module (contacts.py imports
groups.py, so neither can hold it for the other)."""


def known_name(found) -> str:
    """The name in a `Store.contact_of` answer: the one saved in the address
    book, else the nickname the contact chose, else ''."""
    return (found or {}).get("name") or (found or {}).get("pushname") or ""
