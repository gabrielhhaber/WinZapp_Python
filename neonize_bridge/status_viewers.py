"""Who viewed one of this account's own posted statuses.

whatsmeow's own READ receipt is reused for this. In a normal chat a READ
receipt whose MessageSource.IsFromMe is True means "I read this myself, on
another device" (see server.py's read_on_another_device()) — but for the
status@broadcast chat, MessageSource.Sender is who viewed the status, whatever
IsFromMe says: IsFromMe may be set because the status MESSAGE is mine, or
(measured 2026-12-14, a voice status) not set at all. So on status@broadcast
the receipt is a view unless Sender is this account itself (is_own_receipt()),
which is me reading someone else's status on the phone.

Recorded in the same `receipts` table a normal message's per-recipient
delivered/read/played receipts already use (store.py), with stage="viewed" —
one more small list did not earn a table of its own.
"""


def is_own_receipt(viewer, own_users):
    """True when `viewer` (a receipt's Sender) is this account itself, on the
    phone or another device: I read somebody else's status there. That is not
    a view of one of mine, and must not be listed as a viewer."""
    user = str(viewer).partition("@")[0].partition(":")[0]
    return not user or user in own_users


def record_view(db, status_ids, viewer, ts):
    """Remembers that `viewer` viewed each of `status_ids` at `ts`."""
    if status_ids:
        db.receipts(status_ids, viewer, "viewed", ts)


def viewers_of(db, status_id):
    """[{"jid": ..., "t": ...}] of who viewed the account's own status
    `status_id`, oldest view first. The same shape the WPPConnect engine's
    own GET .../status/:id/viewers answers, so the Python client reads
    either engine the same way (status_tab/status_viewers.py)."""
    return [{"jid": who, "t": ts} for who, stage, ts in db.receipts_of(status_id)
            if stage == "viewed"]


def author_to_mark_seen(message):
    """The poster of a stored status of someone else, whose seen receipt is
    owed, or None: the status is unknown, or it is one of mine (a status of
    mine is never marked seen — nobody is owed that receipt)."""
    if not message or message.get("fromMe") or not message.get("isStatus"):
        return None
    author = message.get("author") or message.get("from") or None
    return None if author == "status@broadcast" else author


def deleted_by_another(original, notice):
    """True when a deletion names a stored status that somebody else posted.
    Only the poster can take a status back, and nothing below this checks it.
    Compared by LID alone: a number has two valid forms in some countries, and
    a number and a LID cannot be compared, so those are believed."""
    if not original or not original.get("isStatus"):
        return False

    def lid(message):
        author = str(message.get("author") or message.get("from") or "")
        return author.partition("@")[0].partition(":")[0] if author.endswith("@lid") else ""

    return bool(lid(original) and lid(notice) and lid(original) != lid(notice))
