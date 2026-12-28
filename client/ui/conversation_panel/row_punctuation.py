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

#: Marks that already make a spoken pause at the end of a message.
PAUSES = frozenset(
    ".,;:!?\u2026\u2025\u203c\u2047\u2048\u2049\u203d\u2e2e"   # Latin, ellipsis, ?! forms
    "\u037e"                                                    # Greek question mark
    "\u060c\u061b\u061f\u06d4"                                  # Arabic comma, semicolon, ?, full stop
    "\u0589\u1362\u0964\u0965"                                  # Armenian, Ethiopic, Devanagari
    "\u3001\u3002\uff0c\uff0e\uff1a\uff1b\uff01\uff1f\uff61\uff64"  # CJK and fullwidth
)
#: Quotes and closing brackets that may stand between the pause and the end.
CLOSERS = frozenset(
    ")]}\"'\u201c\u201d\u2018\u2019\u201e\u201f\u00bb\u203a"
    "\u300d\u300f\uff09\uff3d\uff5d\u3009\u300b\u3011\u3015\u3017\u3019\u301b"
)
#: Direction and zero width marks that carry no sound.
INVISIBLE = frozenset("\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\u202a\u202b\u202c\u202d\u202e"
                      "\u2066\u2067\u2068\u2069")

#: How many characters from the end are looked at: enough for any real ending,
#: and a message that ends in thousands of emoji or brackets costs the same.
LOOK_BACK = 64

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


#: Code point ranges whose characters are emoji (or part of an emoji sequence:
#: skin tone modifiers, regional indicator flags, tag characters, variation
#: selectors, the keycap mark). A general category such as "So" is not used: it
#: also holds (c), (r), the degree sign and many signs that are no emoji.
_EMOJI = (
    (0x1F000, 0x1FAFF), (0x2600, 0x27BF), (0x231A, 0x231B), (0x23E9, 0x23F3),
    (0x23F8, 0x23FA), (0x24C2, 0x24C2), (0x25AA, 0x25AB), (0x25B6, 0x25B6),
    (0x25C0, 0x25C0), (0x25FB, 0x25FE), (0x2934, 0x2935), (0x2B05, 0x2B07),
    (0x2B1B, 0x2B1C), (0x2B50, 0x2B50), (0x2B55, 0x2B55), (0x3030, 0x3030),
    (0x303D, 0x303D), (0x3297, 0x3297), (0x3299, 0x3299), (0x20E3, 0x20E3),
    (0xFE0E, 0xFE0F), (0xE0020, 0xE007F),
)
#: Plain text by default, emoji only when the emoji variation selector follows.
_EMOJI_WITH_SELECTOR = ((0x00A9, 0x00A9), (0x00AE, 0x00AE), (0x2122, 0x2122), (0x2139, 0x2139),
                        (0x2194, 0x2199), (0x21A9, 0x21AA), (0x2328, 0x2328), (0x23CF, 0x23CF))
_VARIATION_EMOJI = "\ufe0f"


def _in(ranges, code: int) -> bool:
    for low, high in ranges:
        if low <= code <= high:
            return True
    return False


def _is_emoji_part(text: str, i: int) -> bool:
    """Whether ``text[i]`` belongs to an emoji."""
    code = ord(text[i])
    if code < 0x00A9:
        return False
    if _in(_EMOJI, code):
        return True
    return (i + 1 < len(text) and text[i + 1] == _VARIATION_EMOJI
            and _in(_EMOJI_WITH_SELECTOR, code))


def ends_with_pause(text: str) -> bool:
    """Whether *text* already ends in a mark that makes a pause."""
    i = len(text)
    floor = max(0, i - LOOK_BACK)
    while i > floor:
        char = text[i - 1]
        if char in PAUSES:
            # ":)" and ";)" are faces, not a colon: no pause there.
            return not (char in ":;" and i < len(text) and text[i] in ")]")
        if char == "\u20e3":              # keycap: base, optional selector, then this mark
            i -= 1
            if i and text[i - 1] == _VARIATION_EMOJI:
                i -= 1
            if i and text[i - 1] in "0123456789#*":
                i -= 1
            continue
        if char.isalnum() and (char < "\u00a9" or not _is_emoji_part(text, i - 1)):
            return False                # the usual end of a message, answered at once
        if char in CLOSERS or char in INVISIBLE or char.isspace() or _is_emoji_part(text, i - 1):
            i -= 1
            continue
        return False
    return False


def close_sentence(text: str) -> str:
    """*text* ready to be followed by more: trailing blanks dropped, and a full
    stop added only when it does not already end in a pause. Empty or blank
    text comes back as it is."""
    if not text or text.isspace():
        return text
    base = text.rstrip() if text[-1].isspace() else text
    return base if ends_with_pause(base) else base + "."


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
