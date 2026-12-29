"""What to tell the user when Alt+C or a copy command has nothing to act on.

A shortcut that does nothing leaves a screen reader user guessing whether the
key was received. Every early return of those commands names its reason here
instead, in one short sentence spoken through the central speech path.
"""

NOT_A_MESSAGE = "msg_not_a_message"
NO_TEXT_TO_SHOW = "msg_no_text_to_show"
NO_TEXT_TO_COPY = "msg_no_text_to_copy"


def has_text(text) -> bool:
    """True when *text* holds something a person can read or paste.

    Only spaces and line breaks do not count: a window of blank lines or a
    clipboard of blanks would be as silent as nothing at all.
    """
    return isinstance(text, str) and bool(text.strip())


def feedback_key_for_show(text) -> "str | None":
    """Message key to speak instead of opening the text window, or None."""
    return None if has_text(text) else NO_TEXT_TO_SHOW


def feedback_key_for_copy(text) -> "str | None":
    """Message key to speak instead of copying, or None when *text* can go."""
    return None if has_text(text) else NO_TEXT_TO_COPY
