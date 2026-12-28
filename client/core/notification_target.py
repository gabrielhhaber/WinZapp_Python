"""Which message a notification stands for, for the focus after its activation.

The identity is the message id of the notification's own message key (the one
the toast was built for: a newer message in the same chat replaces the toast,
so a click always means the message its toast shows). Never a row number, the
text, the sender or the time.
"""


def message_id_to_focus(msg_key, jid, same_chat=lambda a, b: a == b) -> str:
    """The id to focus in the conversation *jid*, or "" when there is none or
    the key belongs to another chat (a different jid that is not one of the
    same chat as the window knows it, *same_chat(jid, key jid)*: an id of
    another conversation must never get focus here, and no identity is
    guessed from a similar number."""
    if not isinstance(msg_key, dict):
        return ""
    message_id = msg_key.get("id")
    if not isinstance(message_id, str) or not message_id:
        return ""
    remote = msg_key.get("remoteJid") or ""
    if remote and remote != jid and not same_chat(jid, remote):
        return ""
    return message_id
