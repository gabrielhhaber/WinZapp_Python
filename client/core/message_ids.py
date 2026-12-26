"""The bare id inside a serialized WhatsApp message id.

WPPConnect hands ids in two shapes: a bare ``3EB0...``, and the compound
``false_<jid>_<id>`` (``true_`` for our own), which in a group goes on with
``_<participant>``. Rows, acks, quotes, revokes and the files of a message on
disk are all keyed by the bare one: the third part when there is a third, the
last otherwise.

Reading the other parts (the chat, who sent it) is each caller's own business.
"""


def bare_id(serialized: str) -> str:
    """The bare id of *serialized*; one that is already bare comes back as it is."""
    parts = serialized.split("_")
    return parts[2] if len(parts) > 2 else parts[-1]
