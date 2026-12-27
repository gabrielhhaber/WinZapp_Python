"""Delivery acknowledgement values shared by UI decisions and queued storage."""
STATUS_RANKS = {"0": 0, "2": 2, "3": 3, "4": 4, "5": 5,
                "SERVER_ACK": 2, "SENT": 2, "ACK": 2,
                "DELIVERED": 3, "DELIVERY_ACK": 3, "READ": 4, "PLAYED": 5}


def status_rank(value):
    text = str(value if value is not None else "").strip().upper()
    if text.startswith("-"):
        return -1
    return STATUS_RANKS.get(text, 0)


def normalize_status(value):
    """Canonical app-scale integer, or None for a malformed/unknown value."""
    text = str(value if value is not None else "").strip().upper()
    if text in STATUS_RANKS:
        return STATUS_RANKS[text]
    try:
        number = int(text)
    except (TypeError, ValueError):
        return None
    return number if number < 0 else None


def carry_over_reached_status(new_msgs, old_msgs) -> int:
    """Keep the furthest delivery stage WinZapp already recorded for a message
    the sync is about to replace with the server's copy. Returns how many.

    A sync replaces a chat's records with the server's copies and writes them
    to the database. WhatsApp Web's own ack can lag behind a receipt that
    arrived as a live event (read, played), and the replacement then moved the
    message back to "delivered" on screen and on disk. A stage is one-way, so
    the higher one stays; a failure (-1) is not a stage and is left to the
    server's word, as is any message that WinZapp has no higher stage for.
    """
    reached = {}
    for old in old_msgs or ():
        if not isinstance(old, dict):
            continue
        mid = (old.get("key") or {}).get("id")
        rank = reached_status_rank(old)
        if mid and rank >= 2:
            reached[mid] = max(rank, reached.get(mid, 0))
    if not reached:
        return 0
    carried = 0
    for new in new_msgs or ():
        if not isinstance(new, dict):
            continue
        key = new.get("key") or {}
        mid = key.get("id")
        if not mid or mid not in reached or not key.get("fromMe"):
            continue
        updates = new.get("MessageUpdate")
        if any(status_rank(u.get("status")) < 0 for u in updates or () if isinstance(u, dict)):
            continue
        if status_rank(new.get("status")) < 0 or reached_status_rank(new) >= reached[mid]:
            continue
        new["MessageUpdate"] = list(updates or ()) + [{"status": str(reached[mid])}]
        carried += 1
    return carried


def reached_status_rank(message):
    ranks = [status_rank(message.get("status"))]
    ranks.extend(status_rank(update.get("status"))
                 for update in message.get("MessageUpdate") or []
                 if isinstance(update, dict))
    return max(ranks)
