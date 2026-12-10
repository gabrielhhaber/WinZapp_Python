"""Locale-aware formatting for copied message blocks."""

from datetime import datetime


def format_copied_message(timestamp, sender: str, text: str,
                          datetime_format: str) -> str:
    """Return one WhatsApp-export-style line in the active app locale."""
    if not timestamp:
        return f"{sender}: {text}"
    stamp = datetime.fromtimestamp(timestamp).strftime(datetime_format)
    return f"{stamp} - {sender}: {text}"


# The fields of a copied line, in their default order. A saved choice is a
# list of these names: the ones copied, in the order they are written.
COPY_FIELDS = ("datetime", "sender", "text")
DEFAULT_COPY_FIELDS = COPY_FIELDS
COPY_FIELDS_SETTING = "copy_format_fields"
COPY_ASK_SETTING = "copy_format_ask"


def normalize_copy_fields(value) -> list:
    """*value* reduced to known, distinct field names in their given order.

    A missing or unusable setting gives the default; a list that holds no
    field at all (all unchecked) also gives the default, because copying a
    line with nothing in it is never wanted.
    """
    if not isinstance(value, (list, tuple)):
        return list(DEFAULT_COPY_FIELDS)
    fields = []
    for name in value:
        if name in COPY_FIELDS and name not in fields:
            fields.append(name)
    return fields or list(DEFAULT_COPY_FIELDS)


def copy_fields_from_settings(settings) -> list:
    ui = (settings or {}).get("user_interface", {})
    return normalize_copy_fields(ui.get(COPY_FIELDS_SETTING))


def copy_asks_first(settings) -> bool:
    ui = (settings or {}).get("user_interface", {})
    return bool(ui.get(COPY_ASK_SETTING, False))


def move_field(order: list, index: int, step: int) -> int:
    """Move ``order[index]`` by *step* (-1 up, +1 down) inside *order* and
    return its new index; at either end nothing moves and *index* comes back."""
    target = index + step
    if not (0 <= index < len(order)) or not (0 <= target < len(order)):
        return index
    order[index], order[target] = order[target], order[index]
    return target


def format_copy_line(timestamp, sender: str, text: str, fields,
                     datetime_format: str) -> str:
    """One copied line with only *fields*, written in that order.

    A field follows the previous one after " - ", except after the sender,
    which takes ": ". The default order gives the long-standing
    "<date time> - <sender>: <text>". A message without a timestamp simply
    has no date-time part.
    """
    values = {"sender": sender, "text": text}
    if timestamp:
        values["datetime"] = datetime.fromtimestamp(timestamp).strftime(
            datetime_format)
    line = ""
    previous = None
    for name in normalize_copy_fields(fields):
        value = values.get(name)
        if value is None:
            continue
        if previous is not None:
            line += ": " if previous == "sender" else " - "
        line += value
        previous = name
    return line


def dialog_rows(selected) -> "tuple[list, set]":
    """(every field in dialog order, checked fields) for a saved choice: the
    chosen ones first, in their order, then the others in default order."""
    chosen = normalize_copy_fields(selected)
    order = chosen + [name for name in COPY_FIELDS if name not in chosen]
    return order, set(chosen)


def fields_from_dialog(order, checked) -> list:
    """The saved choice for a dialog state: checked fields, in row order."""
    return [name for name in order if name in checked]
