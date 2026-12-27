"""What the virtual buffer's Previous / Next chat keys say for a chat, and in what order.

"Like the conversation list" (the default) reads the row as the list shows it.
"Custom" reads only the parts the user checked, in the order they chose, so
someone who reads messages with the Messages buffer anyway can hear a short
summary instead: "Ana, 5 unread messages, typing...". The chat name is always
read. Settings live under ``accessibility``; the window is
ui/dialogs/vb_chat_announcement_dialog.py, the reading main_window/vb_chat_text.py (spoken by main_window/virtual_buffer_chats.py).
"""

MODE_SETTING = "virtual_buffer_chat_announcement"
FIELDS_SETTING = "virtual_buffer_chat_fields"
LIST, CUSTOM = "list", "custom"

NAME = "name"
FIELDS = (NAME, "unread", "activity", "preview", "pinned", "muted", "archived", "blocked",
          "position")
DEFAULT_FIELDS = (NAME, "unread", "activity")


def announcement_mode(settings) -> str:
    accessibility = (settings or {}).get("accessibility", {})
    return CUSTOM if accessibility.get(MODE_SETTING) == CUSTOM else LIST


def normalize_fields(value) -> list:
    """Known, distinct fields in their given order, the name always among them
    (first when it was missing). Unusable values give the default."""
    if not isinstance(value, (list, tuple)):
        return list(DEFAULT_FIELDS)
    fields = []
    for name in value:
        if name in FIELDS and name not in fields:
            fields.append(name)
    if NAME not in fields:
        fields.insert(0, NAME)
    return fields


def fields_from_settings(settings) -> list:
    accessibility = (settings or {}).get("accessibility", {})
    return normalize_fields(accessibility.get(FIELDS_SETTING))


def dialog_rows(selected) -> "tuple[list, set]":
    """(every field in dialog order, checked fields): the chosen ones first, in
    their order, then the others in default order."""
    chosen = normalize_fields(selected)
    return chosen + [f for f in FIELDS if f not in chosen], set(chosen)


def fields_from_dialog(order, checked) -> list:
    return normalize_fields([f for f in order if f in checked])


def compose(fields, parts: dict) -> str:
    """The parts that have something to say, in *fields* order."""
    return ", ".join(parts[f] for f in fields if parts.get(f))
