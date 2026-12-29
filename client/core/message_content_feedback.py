"""What to tell the user when Alt+C or a copy command has nothing to act on.

A shortcut that does nothing leaves a screen reader user guessing whether the
key was received. Every early return of those commands names its reason here
instead, in one short sentence spoken through the central speech path. The
sentence is heard right after the row: it must never deny a text the row has
just read.
"""

from core import channel_invites, commerce, group_invites
from core.business_message_content import TYPES as BUSINESS_MESSAGE_TYPES
from core.events import EVENT_MESSAGE_TYPE
from core.polls import POLL_MESSAGE_TYPES

NOT_A_MESSAGE = "msg_not_a_message"
NO_TEXT_TO_SHOW = "msg_no_text_to_show"
NO_TEXT_TO_COPY = "msg_no_text_to_copy"
NO_CAPTION_TO_COPY = "msg_no_caption_to_copy"

TEXT_MESSAGE_TYPES = ("conversation", "extendedTextMessage")

# Messages with no body field of their own whose row says what they hold: the
# question and options of a poll, a bank's message with buttons, who joined the
# group. A picture, a voice message, a location or a call is not here: its row
# only names the kind, and "no text" is true of it, unless a transcription or a
# description was asked for in the line (_message_inline_text of the rendering
# mixin, which the commands read last).
ROW_IS_THE_TEXT = BUSINESS_MESSAGE_TYPES | frozenset({
    *POLL_MESSAGE_TYPES, EVENT_MESSAGE_TYPE, "groupNotification",
    *channel_invites.INVITE_TYPES, *group_invites.INVITE_TYPES,
    "buttonsResponseMessage", "listResponseMessage",
    "reactionMessage",          # a row of its own only when the settings say so
    "stickerPackMessage",
    commerce.ORDER_MESSAGE_TYPE, commerce.ORDER_UPDATE_MESSAGE_TYPE,
    commerce.PRODUCT_MESSAGE_TYPE,
})


# What such a row reads when the message came with nothing in it. These are
# WinZapp's own words about it, not a text of the message.
EMPTY_ROW_KEYS = ("business_template_unavailable", "interactive_reply", "list_reply")


def carries_text(msg: dict) -> bool:
    """True for a kind of message whose text can be shown and copied: what the
    menu offers and the shortcuts act on. A caption is another matter."""
    msg_type = (msg or {}).get("messageType", "")
    return msg_type in TEXT_MESSAGE_TYPES or msg_type in ROW_IS_THE_TEXT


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


def feedback_key_for_caption(caption) -> "str | None":
    """The same for "Copy caption", which a message full of text may not have."""
    return None if has_text(caption) else NO_CAPTION_TO_COPY
