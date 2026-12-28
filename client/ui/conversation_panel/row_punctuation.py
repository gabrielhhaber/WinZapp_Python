"""The punctuation WinZapp itself adds when it puts a message row together.

Presentation only: the message text, what is copied, sent, searched or stored
never goes through here. Pure, no wx, and cheap: only the last few characters
of a body are looked at, no regular expression and no cache.

A screen reader pauses at a full stop and at a line break. By default a row
has none of the extra ones: each is a box the user can check (Settings >
Accessibility > Spoken content, ``PAUSE_OPTIONS`` below), because the pauses
slow down quick reading. With ``AFTER_MESSAGE`` checked the body of a message is
closed with a full stop before the time and the status follow, unless the user's own text already ends in a mark
that pauses (full stop, comma, question or exclamation mark, colon, semicolon,
ellipsis and their Arabic, CJK and fullwidth forms), possibly followed by
closing quotes or brackets, emoji or invisible direction marks:

    Znam            ->  Znam.
    Znam!           ->  Znam!
    "da!"           ->  "da!"
    (valjda)        ->  (valjda).
    sutra :)        ->  sutra :).
    sutra 😊        ->  sutra 😊.
    sutra! 😊       ->  sutra! 😊

The apostrophe, slash, underscore, hyphen and the characters inside a link are
not pauses, so a link at the end of a message is closed like any other word.
"""
from __future__ import annotations

from core.sentence_end import (  # noqa: F401  (re-exported: the rule moved to core)
    CLOSERS, INVISIBLE, LOOK_BACK, PAUSES, close_sentence, ends_with_pause)

#: The optional pauses, stored as a list of these names in
#: ``user_interface.message_row_pauses``; none is on by default.
AFTER_MESSAGE = "after_message"        # full stop between the message and the time
QUOTED_LINE = "quoted_line"            # the quoted message on a line of its own
REACTIONS_LINE = "reactions_line"      # the reactions on a line of their own
REACTIONS_COLON = "reactions_colon"    # a colon after the word "Reactions"
#: In the order the Settings list shows them.
PAUSE_OPTIONS = (AFTER_MESSAGE, QUOTED_LINE, REACTIONS_LINE, REACTIONS_COLON)

SETTING = "message_row_pauses"


def row_pauses(settings) -> frozenset:
    """The pauses the user turned on; anything missing or unknown is off."""
    ui = settings.get("user_interface") if isinstance(settings, dict) else None
    value = ui.get(SETTING) if isinstance(ui, dict) else None
    if not isinstance(value, (list, tuple)):
        return frozenset()
    return frozenset(name for name in PAUSE_OPTIONS if name in value)


#: What separates the quoted message and the reactions from the rest of a row
#: when their own line is asked for:
#: a line feed, chosen after a listening test with NVDA and a braille display.
#: Both list controls (SysListView32, LISTBOX) keep it inside one item, so one
#: WhatsApp message stays one list item.
LINE_BREAK = "\n"


def join_after(text: str, piece: str, separator: str = " ") -> str:
    """*piece* as a new sentence after *text*, or just *text* when it is empty.
    The time and status follow the message on the same line (a space); the
    quoted message and the reactions pass ``LINE_BREAK``. Only for the pauses
    the user turned on; ``join_clause()`` is the plain way."""
    if not piece:
        return text
    if not text or text.isspace():
        return piece                # nothing to follow: no leading blank
    return close_sentence(text) + separator + piece


def join_clause(text: str, piece: str) -> str:
    """*piece* as one more comma clause after *text*, with no extra pause. A
    text that already ends in a full stop gets only the space."""
    if not piece:
        return text
    if not text or text.isspace():
        return piece
    text = text.rstrip()            # no blank before the comma
    return f"{text} {piece}" if text.endswith(".") else f"{text}, {piece}"
