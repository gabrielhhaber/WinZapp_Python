"""Messages received through someone else's broadcast list.

WhatsApp delivers them with the list ('<id>@broadcast') as the chat and the
contact only as the sender, but its own apps show them in the 1:1 conversation
with that contact. Filed under the list they made up a conversation named after
the contact's profile nickname, not the address-book name, and nothing could be
sent from it (whatsmeow does not send to a broadcast list).

Only the read and played receipts still go to the list, so each message keeps
which list brought it (`broadcastList`) and the address that sent it
(`broadcastSender`), which is not always the one the conversation is filed
under. Tested in test_broadcast_lists.py.
"""
import msgmap
from chat_listing import is_broadcast


def sender_chat(existing_chat, sender, sender_alt=""):
    """The 1:1 chat a list message belongs to: the sender's conversation, by
    either of their addresses (ChatAlias.existing_chat also knows the number/LID
    mapping), else a new one under the sending address."""
    for jid in (sender, sender_alt):
        found = existing_chat(jid) if jid else ""
        if found:
            return found
    return sender or sender_alt


def chat_of_receipt(db, chat, ids):
    """Where the messages a receipt on *chat* names were stored: for a list,
    the sender's conversation; any other chat is left as it is."""
    if not is_broadcast(chat):
        return chat
    for mid in ids:
        stored = db.wpp_message(mid)
        if stored and stored.get("broadcastList"):
            return msgmap.jid_whatsmeow(stored["id"]["remote"])
    return chat
