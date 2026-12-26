"""A status its poster deleted leaves the Status tab.

The deletion arrives under the id of the status it withdraws (see "revoked" in
core/websocket_client.py), so the status cache took it for a second copy of a
status it already had and dropped it: the deleted status stayed listed until it
expired, 24 hours later.

The cached record becomes the tombstone, in place, like a conversation's
(core/revoked_copies.py), instead of being removed. The Status tab never lists a
tombstone, and it keeps the status away: a write of the same record still on its
way to the database then writes the tombstone, and the original arriving after
its deletion finds the id taken. It expires with the status.

No wx here.
"""

from core.revoked_copies import mark_copies_revoked
from core.revoked_record import is_revoked_record
from core.transcription.stored import TRANSCRIPTION_KEY


def _id_of(record) -> str:
    key = record.get("key") if isinstance(record, dict) else None
    return (key or {}).get("id", "") or ""


def revoked_ids(answer, records) -> set:
    """Ids of the statuses a GET /statuses answer says were deleted.

    `answer` is the raw one: the Neonize bridge lists them under "revoked".
    `records` are its statuses, normalized: WhatsApp Web's store can keep the
    deletion itself among them."""
    listed = answer.get("revoked") if isinstance(answer, dict) else None
    ids = {i for i in (listed or ()) if isinstance(i, str) and i}
    ids.update(_id_of(record) for record in records if is_revoked_record(record))
    ids.discard("")
    return ids


def mark_statuses_revoked(updates, ids) -> list:
    """Turn the cached statuses with these ids into tombstones. `updates` is
    MainWindow._status_updates. Answers the (participant, record) pairs that
    changed, for the caller to write."""
    changed = []
    for participant, bucket in list(updates.items()):
        for record in list(bucket or ()):
            msg_id = _id_of(record)
            if msg_id in ids and mark_copies_revoked(
                    [record], msg_id, {"protocolMessage": {"type": "REVOKE", "key": msg_id}},
                    drop_keys=(TRANSCRIPTION_KEY,)):
                changed.append((participant, record))
    return changed


def withdrawn_ids(updates) -> set:
    """Ids of the cached statuses that are tombstones."""
    ids = {_id_of(record) for bucket in list(updates.values())
           for record in list(bucket or ()) if is_revoked_record(record)}
    ids.discard("")
    return ids


def without_withdrawn(my_statuses, contacts, ids, viewed_ids=()):
    """The loaded lists without the statuses in `ids`. The server's copy of a
    deleted status can come with an answer that was asked for before the
    deletion. A contact left with none leaves too, and one that lost a status
    not seen yet may now have seen them all."""
    def kept(statuses):
        return [s for s in statuses or () if _id_of(s) not in ids]

    left = []
    for entry in contacts:
        statuses = kept(entry.get("statuses"))
        if not statuses:
            continue
        if len(statuses) != len(entry["statuses"]):
            entry = {**entry, "statuses": statuses,
                     "viewed_all": all(_id_of(s) in viewed_ids for s in statuses)}
        left.append(entry)
    return kept(my_statuses), left
