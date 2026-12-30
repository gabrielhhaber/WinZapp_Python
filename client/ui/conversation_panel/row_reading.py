"""How a message row is put together, and the reading profile that orders it
(Settings > Accessibility > Spoken content, ``user_interface.message_reading_profile``).

Pure, no wx: ``_render_message_line()`` gathers the pieces of a row (sender,
body, time, status, ...) and ``compose_row_line()`` joins them.

* ``default`` is the row WinZapp always read: sender, body, time, status. The
  marks between the parts are commas, no space before them; the extra pauses
  the user may turn on are in ui/conversation_panel/row_punctuation.py.
* ``content_first`` puts the message before who sent it, when and its state, so
  the reader says the content at once. The "starred / forwarded / pinned at the
  start" settings are still honoured: the user asked to hear those first. A
  classic ListView row is cut at 511 UTF-16 units by SysListView32; a long row
  would lose its sender, time and status in that cut, so when the content-first
  line does not fit the row keeps the default order (the sender survives, and
  "Ler mais" reads what was cut, as for any long row).
* ``concise`` drops the sender when the previous message came from the same
  person and the time when it equals the previous message's, to spare the
  listener the repetition.
"""

from ui.conversation_panel.own_sender import row_lead
from ui.conversation_panel.row_order import compose_row
from ui.conversation_panel import row_punctuation
from ui.conversation_panel.row_punctuation import (
    AFTER_MESSAGE, QUOTED_LINE, REACTIONS_LINE, close_sentence, join_after, join_clause,
)

DEFAULT = "default"
CONTENT_FIRST = "content_first"
CONCISE = "concise"
#: In the order the Settings choice lists them.
PROFILES = (DEFAULT, CONTENT_FIRST, CONCISE)

SETTING = "message_reading_profile"

# Same unit the messages list uses (see message_rows._LIST_CTRL_TEXT_UNITS).
CLASSIC_ROW_LIMIT = 511


def reading_profile(settings) -> str:
    """The chosen profile; anything missing or unknown reads as the default."""
    ui = settings.get("user_interface") if isinstance(settings, dict) else None
    value = ui.get(SETTING, DEFAULT) if isinstance(ui, dict) else DEFAULT
    return value if value in PROFILES else DEFAULT


def same_sender(previous, msg) -> bool:
    """Whether two message records come from the same person, by identity.

    Conservative: a sender known under two JID forms (@lid and phone) counts
    as two, which only keeps the name in the row. In a group a message with no
    participant is never "the same"; in a one-to-one chat the other side is.
    """
    if not isinstance(previous, dict) or not isinstance(msg, dict):
        return False
    if previous.get("_type") or msg.get("_type"):
        return False
    key_p, key_m = previous.get("key") or {}, msg.get("key") or {}
    if bool(key_p.get("fromMe")) != bool(key_m.get("fromMe")):
        return False
    if key_m.get("fromMe"):
        return True
    who_p = key_p.get("participant") or previous.get("participant") or ""
    who_m = key_m.get("participant") or msg.get("participant") or ""
    if who_p or who_m:
        return who_p == who_m
    return not str(key_m.get("remoteJid") or "").endswith("@g.us")


def _units(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def row_remainder(line: str, limit: int = CLASSIC_ROW_LIMIT) -> str:
    """What a classic list row cuts off: the part of *line* after its first
    *limit* UTF-16 units, "" when it all fits. Counted in units, as the control
    cuts: an emoji outside the BMP is two, and a cut by characters would read
    some of the row twice.

    One encoding and a slice of it, not a walk over the characters: it runs on
    every focus change, and a 20000-character line cost 240 microseconds that
    way, more than building the row."""
    if len(line) * 2 <= limit:      # no character is more than two units
        return ""
    data = line.encode("utf-16-le", "surrogatepass")
    cut = limit * 2
    if len(data) <= cut:
        return ""
    # A pair the limit falls inside is read whole from its first half.
    if 0xD800 <= int.from_bytes(data[cut - 2:cut], "little") < 0xDC00:
        cut -= 2
    return data[cut:].decode("utf-16-le", "surrogatepass")


def selected_reserve(marker: str, position: str, is_selected: bool) -> int:
    """Units the "selected" marker (and its space) adds to a row after it is
    composed, to be taken off the row limit so the marker cannot push the
    time and status past the cut."""
    if not is_selected:
        return 0
    return _units(f"{marker} " if position == "start" else f" {marker}")


def _wrap_prefixes(first: str, parts: dict) -> str:
    """The words the user asked to hear at the very start, outermost last:
    pinned, then starred, then forwarded (the order the row always used)."""
    if parts.get("pinned"):
        first = f"{parts['pinned']}, {first}"
    if parts.get("starred_prefix"):
        first = f"{parts['starred_prefix']}, {first}"
    if parts.get("forwarded_prefix"):
        first = f"{parts['forwarded_prefix']}, {first}"
    if parts.get("comments"):
        first += f", {parts['comments']}"
    return first


def _trailing(parts: dict) -> list:
    """What follows the time, as separate clauses."""
    return [parts.get(k) for k in ("status", "edited", "forwarded_suffix", "starred_suffix", "label")
            if parts.get(k)]


def _with_tail(line: str, parts: dict, pauses) -> str:
    """*line* followed by the quoted message, the reactions, the position and
    the upload progress. By default they stay on the line, the reactions as a
    sentence of their own as they always were; each pause the user turned on
    changes its own join only."""
    for key in ("quoted", "reactions", "position", "upload"):
        piece = parts.get(key)
        if not piece:
            continue
        piece = piece.lstrip(", ")
        if key == "quoted" and QUOTED_LINE in pauses:
            piece = close_sentence(piece[:1].upper() + piece[1:])
            line = join_after(line, piece, row_punctuation.LINE_BREAK)
        elif key == "reactions" and REACTIONS_LINE in pauses:
            line = join_after(line, piece, row_punctuation.LINE_BREAK)
        elif key == "reactions" and line.strip():
            line += f" {piece}" if line.endswith(".") else f". {piece}"
        elif key in ("position", "upload") and AFTER_MESSAGE in pauses:
            line = join_after(line, piece)
        else:
            line = join_clause(line, piece)
    return line


def _metadata_after(first: str, parts: dict, clauses: list, pauses) -> str:
    """*first* then the metadata (time, status, ...): ``Ana: Ola, 13:38,
    Delivered``, or with the pause after the message ``Ana: Ola. 13:38,
    Delivered.`` (the last full stop only when a status-like clause was said).
    Nothing is added where there is no metadata."""
    if not clauses:
        return first
    if AFTER_MESSAGE not in pauses:
        return join_clause(first, ", ".join(clauses))
    line = join_after(first, ", ".join(clauses))
    return close_sentence(line) if _trailing(parts) else line


def _default_line(parts: dict, hide_sender: bool, time_str: str, pauses) -> str:
    if parts.get("system"):
        first = parts["body"]
    else:
        first = row_lead(parts.get("sender", ""), parts.get("replying_to", ""),
                         parts["body"], hide_sender)
    # The prefixes wrap the lead, the comment count follows it.
    first = _wrap_prefixes(first, parts)
    clauses = ([time_str] if time_str else []) + _trailing(parts)
    return _with_tail(_metadata_after(first, parts, clauses, pauses), parts, pauses)


def _content_first_line(parts: dict, time_str: str, pauses) -> str:
    first = _wrap_prefixes(parts["body"], parts)
    header = ""
    if not parts.get("system") and not parts.get("hide_sender"):
        header = parts.get("sender", "")
        if parts.get("replying_to"):
            header = f"{header}, {parts['replying_to']}" if header else parts["replying_to"]
    elif not parts.get("system") and parts.get("replying_to"):
        header = parts["replying_to"]
    clauses = [x for x in [header, time_str, *_trailing(parts)] if x]
    if clauses and AFTER_MESSAGE not in pauses:
        # This profile always closed the message before who sent it.
        stop = " " if first.rstrip().endswith((".", "!", "?", "\u2026", ":")) else ". "
        return _with_tail(first + stop + ", ".join(clauses), parts, pauses)
    return _with_tail(_metadata_after(first, parts, clauses, pauses), parts, pauses)


def _custom_line(parts: dict, order, time_str: str, pauses) -> str:
    """The row in the user's own five-part order (Settings > Accessibility >
    Spoken content > reading order): the message, the name, the reply
    reference, the time and the status where they put them. The start markers
    (pinned, starred, forwarded) still open the row, and the quoted preview,
    reactions, position and upload progress still follow it, as in any
    profile. A system event has no sender or reply part."""
    system = bool(parts.get("system"))
    sender = "" if system or parts.get("hide_sender") else parts.get("sender", "")
    reply = "" if system else parts.get("replying_to", "")
    status = ", ".join(_trailing(parts))
    first = _wrap_prefixes(compose_row(order, parts["body"], sender, reply,
                                       time_str, status,
                                       AFTER_MESSAGE in pauses), parts)
    return _with_tail(first, parts, pauses)


def compose_row_line(parts: dict, profile: str = DEFAULT, *, repeat_sender: bool = False,
                     repeat_time: bool = False, custom_order=None,
                     max_units: int | None = None, pauses=frozenset()) -> str:
    """The row text, before the "selected" marker.

    *parts* holds finished strings, empty when absent: ``body`` (always),
    ``sender``, ``replying_to``, ``hide_sender`` (bool), ``system`` (bool: the
    body alone leads), ``pinned``, ``starred_prefix``, ``forwarded_prefix``,
    ``comments``, ``time``, ``status``, ``edited``, ``forwarded_suffix``,
    ``starred_suffix``, ``label``, ``quoted``, ``reactions``, ``position``, ``upload``.
    ``repeat_sender`` / ``repeat_time`` say the previous message had the same
    sender / time (only the concise profile acts on them). *custom_order* is a
    valid five-part order from ui.conversation_panel.row_order and wins over
    the profile. *max_units* is the classic list's row limit, or None for the
    listbox. *pauses* is ``row_punctuation.row_pauses()``: the extra pauses the
    user turned on.
    """
    hide = bool(parts.get("hide_sender"))
    time_str = parts.get("time", "")
    if custom_order:
        line = _custom_line(parts, custom_order, time_str, pauses)
        if max_units is None or _units(line) <= max_units:
            return line
        return _default_line(parts, hide, time_str, pauses)
    if profile == CONTENT_FIRST:
        line = _content_first_line(parts, time_str, pauses)
        if max_units is None or _units(line) <= max_units:
            return line
        return _default_line(parts, hide, time_str, pauses)
    if profile == CONCISE:
        hide = hide or repeat_sender
        if repeat_time:
            time_str = ""
    return _default_line(parts, hide, time_str, pauses)
