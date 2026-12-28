"""The order in which a message-list row reads its five parts: the message, the
sender's name, the reply reference, the time and the delivery status.

Settings > Accessibility > Spoken content > "Reading order...". Only the list
rows follow it; spoken announcements and toasts do not.

The setting is ``speech_content.message_row_order``, a list of the five field
names. While it is missing or malformed the row follows the reading profile
(``user_interface.message_reading_profile``, ui/conversation_panel/row_reading.py),
so nobody's row changes until they open the dialog.
"""

from ui.conversation_panel.row_punctuation import close_sentence

MESSAGE = "message"
SENDER = "sender"
REPLY = "reply"
TIME = "time"
STATUS = "status"

FIELDS = (MESSAGE, SENDER, REPLY, TIME, STATUS)
#: What the default profile reads today, and what the dialog starts from.
NAME_FIRST = (SENDER, REPLY, MESSAGE, TIME, STATUS)
MESSAGE_FIRST = (MESSAGE, SENDER, REPLY, TIME, STATUS)


def valid_order(value) -> bool:
    return (isinstance(value, (list, tuple)) and len(value) == len(FIELDS)
            and all(isinstance(item, str) for item in value)
            and set(value) == set(FIELDS))


def saved_order(settings):
    """The order the user saved, or None while they never changed it: the
    reading profile decides the row then."""
    sc = settings.get("speech_content") if isinstance(settings, dict) else None
    if not isinstance(sc, dict):
        return None
    saved = sc.get("message_row_order")
    return tuple(saved) if valid_order(saved) else None


def compose_row(order, message: str, sender: str, reply: str, time: str, status: str,
                pause_after_message: bool = False) -> str:
    """The row text for *order*. Empty parts are left out. A colon follows the
    name or reply reference only when the message comes right after it; every
    other join is a comma. With *pause_after_message*, what follows the message
    starts a new sentence (it is closed with a full stop unless it already
    pauses) and a row that ends with the status ends with a full stop."""
    values = {MESSAGE: message, SENDER: sender, REPLY: reply, TIME: time, STATUS: status}
    text = ""
    previous = None
    for field in order:
        value = values.get(field) or ""
        if not value.strip():
            continue
        if previous == MESSAGE and pause_after_message:
            text = close_sentence(text) + " "
        elif previous is not None:
            text += ": " if field == MESSAGE and previous in (SENDER, REPLY) else ", "
        text += value
        previous = field
    if previous == STATUS and pause_after_message:
        text = close_sentence(text)
    return text
