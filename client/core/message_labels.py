"""The user's own label on a message (issue 1125).

A label is free text kept only on this computer, inside the stored message,
next to the star flags. It follows the message through a re-sync (see
core/message_stars.py) and is read with the row and by the search in the
open conversation, so a photo or video whose file is no longer kept, with no
caption, stays identifiable.
"""

import re

LABEL_FIELD = "localLabel"
#: UTF-16 units kept: long enough for a sentence, short enough for a row.
MAX_LABEL_UNITS = 200


def normalize_label(text) -> str:
    """One line, single spaces, at most MAX_LABEL_UNITS UTF-16 units; "" when
    nothing is left (which removes the label)."""
    label = re.sub(r"\s+", " ", str(text or "")).strip()
    while len(label.encode("utf-16-le")) // 2 > MAX_LABEL_UNITS:
        label = label[:-1]
    return label.rstrip()


def message_label(message) -> str:
    """The label of *message*, "" when it has none."""
    value = (message or {}).get(LABEL_FIELD)
    return value.strip() if isinstance(value, str) else ""


def carry_label(result: dict, incoming: dict, stored: dict) -> dict:
    """Keep the stored label on *result* when *incoming* says nothing about
    it; an incoming label, even "" (removed), wins."""
    if LABEL_FIELD not in incoming and message_label(stored):
        result[LABEL_FIELD] = stored[LABEL_FIELD]
    return result


def apply_label(message: dict, label: str) -> None:
    """Set or remove the label on the in-memory message."""
    if label:
        message[LABEL_FIELD] = label
    else:
        message.pop(LABEL_FIELD, None)
