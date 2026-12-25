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
