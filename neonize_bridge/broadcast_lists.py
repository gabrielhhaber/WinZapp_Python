"""Messages received through someone else's broadcast list.

WhatsApp delivers them with the list ('<id>@broadcast') as the chat and the
contact only as the sender, but its own apps show them in the 1:1 conversation
with that contact. Filed under the list they made up a conversation named after
the contact's profile nickname, not the address-book name, and nothing could be
sent from it (whatsmeow does not send to a broadcast list).

Only the read and played receipts still go to the list, so each message keeps
which list brought it (`broadcastList`). Tested in test_broadcast_lists.py.
"""
import msgmap


def is_list(jid):
    """A broadcast list. The status board is a different thing."""
    jid = str(jid or "")
    return jid.endswith("@broadcast") and jid != "status@broadcast"


def sender_chat(exists, sender, sender_alt=""):
    """The 1:1 chat a list message belongs to: the sender's, under whichever of
    their two addresses (number or LID) is already a conversation here."""
    known = [jid for jid in (sender, sender_alt) if jid]
    return next((jid for jid in known if exists(jid)), known[0] if known else "")


def chat_of_receipt(db, chat, ids):
    """Where the messages a receipt on *chat* names were stored: for a list,
    the sender's conversation; any other chat is left as it is."""
    if not is_list(chat):
        return chat
    for mid in ids:
        stored = db.wpp_message(mid)
        if stored and stored.get("broadcastList"):
            return msgmap.jid_whatsmeow(stored["id"]["remote"])
    return chat
