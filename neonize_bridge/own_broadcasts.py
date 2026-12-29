"""Messages I sent from the phone through one of my broadcast lists.

The phone sends one to every contact of the list and shows it in the 1:1
conversation with each; no list conversation is shown. A linked device gets it
once, with the list ('<id>@broadcast') as the chat, so it is filed here in each
recipient's conversation. The recipients come with the message; when they do
not, it waits under the list (no chat row, so nothing shows) and each delivery
receipt, which names its recipient, files the copy.

Every copy keeps `broadcastList` and `broadcastRecipient` (the addresses of its
contact): their ticks and reactions are only theirs. Tested in
test_own_broadcasts.py.
"""
import logging

import msgmap
from broadcast_lists import sender_chat
from proto_access import jid_text
from redaction import redact

log = logging.getLogger("bridge")


def _addresses(*jids):
    return [msgmap.jid_wpp(j) for j in jids if j]


def _both(s, jid):
    """`jid` and the contact's other address (number <-> LID) when known."""
    try:
        return [jid, s._other_address(jid)]
    except Exception:
        log.exception("the other address of a list recipient")
        return [jid]


def _mark(list_jid, addresses):
    return {"broadcastList": msgmap.jid_wpp(list_jid), "broadcastRecipient": addresses}


def _target_of(message):
    """The id of the message a notice (edit, deletion, reaction, pin) is about."""
    edit = msgmap.edit(message)
    if edit is not None:
        return edit[0]
    reaction = msgmap.reaction(message)
    if reaction is not None:
        return reaction[0]
    pin = msgmap.pin(message)
    if pin is not None:
        return pin[0]
    inner = msgmap.unwrap(message)
    if inner.HasField("protocolMessage"):
        return inner.protocolMessage.key.ID
    return ""


def targets(s, source, message, list_jid):
    """[(chat, mark)] to file my list message in; [] when nobody is known."""
    found = {}
    for r in getattr(source, "BroadcastRecipients", ()) or ():
        lid, pn = jid_text(r.LID), jid_text(r.PN)
        chat = sender_chat(s.existing_chat, lid, pn)
        if chat:
            found[chat] = _mark(list_jid, _addresses(lid, pn))
    log.info("broadcast list message of mine: %d recipient(s) named", len(found))
    if not found:       # a notice about a message already filed goes where it is
        target = _target_of(message)
        for chat, w in s.db.copies(target) if target else ():
            if w.get("broadcastRecipient"):
                found[chat] = _mark(list_jid, w["broadcastRecipient"])
    return list(found.items())


def receipt_chat(s, list_jid, sender, sender_alt, ids):
    """The 1:1 chat a delivery/read receipt on my list is about, filing the
    messages there first if they are not yet; '' when none of them is a list
    message of mine (or nobody is named)."""
    if sender and not sender_alt:
        sender_alt = _both(s, sender)[-1]
    addresses = _addresses(sender, sender_alt)
    if not addresses:
        return ""
    result, chat = "", ""
    for mid in ids:
        rows = [(c, w) for c, w in s.db.copies(mid) if w.get("fromMe")
                and (w.get("broadcastRecipient") or c == list_jid)]
        if not rows:
            continue
        mine = next((c for c, w in rows
                     if set(addresses) & set(w.get("broadcastRecipient") or ())), "")
        chat = mine or chat or sender_chat(s.existing_chat, sender, sender_alt)
        result = chat
        if mine:
            continue
        held, original = next(((c, w) for c, w in rows if c == list_jid), rows[0])
        stored = next((w for c, w in rows if c == chat), None)
        _file_copy(s, mid, original, chat, _mark(list_jid, addresses), stored)
    return result


def _file_copy(s, mid, original, chat, mark, stored):
    """Stores `original` in `chat` and tells the app. The original waiting under
    the list is kept (it has no chat row): later recipients are filed from it,
    whatever was done to the other copies."""
    if stored is not None:      # one more address of a contact who already has it
        known = stored.get("broadcastRecipient") or []
        s.db.change_message(mid, only_chat=chat, broadcastRecipient=list(
            dict.fromkeys([*known, *mark["broadcastRecipient"]])))
        return
    remote = msgmap.jid_wpp(chat)
    key = dict(original["id"], remote=remote, _serialized=f"true_{remote}_{mid}")
    w = dict(original, id=key, to=remote, **mark)
    w.pop("star", None)         # another contact's copy, when there is no original
    if w.get("latestEditMsgKey"):
        w["latestEditMsgKey"] = msgmap.message_key(chat, True, w["latestEditMsgKey"]["id"])
    s.db.message(chat, w, s.db.media_record(mid))
    s.db.on_arrival(chat, w["t"], True)
    log.info("broadcast list message of mine filed in %s", redact(chat))
    s.emit("received-message", {"session": s.name, "response": w})


def history_rows(s, list_jid, rows, conversation):
    """The history rows of one of my lists, each message of mine moved to the
    chats of the contacts the phone says received it (`userReceipt`); a message
    it names nobody for stays under the list."""
    if not any(w.get("fromMe") for _, w, _ in rows):
        return rows
    receipts = {h.message.key.ID: [r.userJID for r in h.message.userReceipt if r.userJID]
                for h in conversation.messages}
    out = []
    for jid, w, raw in rows:
        mid = w["id"]["id"]
        people = receipts.get(mid) if w.get("fromMe") else None
        if not people:
            out.append((jid, w, raw))
            continue
        for person in dict.fromkeys(people):
            chat = sender_chat(s.existing_chat, person)
            remote = msgmap.jid_wpp(chat)
            key = dict(w["id"], remote=remote, _serialized=f"true_{remote}_{mid}")
            out.append((chat, dict(w, id=key, to=remote,
                                   **_mark(list_jid, _addresses(*_both(s, person)))), raw))
    return out
