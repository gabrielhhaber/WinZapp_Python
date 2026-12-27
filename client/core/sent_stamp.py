"""The server's time for a message this client just sent.

A row being sent carries the PC clock (core/pending_timestamp.py). The
WPPConnect server announces the sent message again (the echo), and
on_new_message() replaces that stamp with the server's. The Neonize bridge
announces no echo for an ordinary send, so the row kept the PC clock: with it
ahead of the server, a reply that arrived right after sorted *above* the
message it answered, and the chat list's preview, which picks the newest stamp,
showed the user's own message instead of the reply.
"""

from core.remote_deletions import message_timestamp_seconds


def apply_server_stamp(records, message_id, seconds) -> bool:
    """Give the own record *message_id* the server's *seconds* and put *records*
    back in chronological order. True when something changed.

    Only a record this account sent is touched, and only by a usable stamp. The
    sort is stable: records with equal stamps keep their arrival order.
    """
    if not message_id or not isinstance(seconds, int) or isinstance(seconds, bool) or seconds <= 0:
        return False
    target = next((r for r in records or ()
                   if isinstance(r, dict)
                   and (r.get("key") or {}).get("id") == message_id
                   and (r.get("key") or {}).get("fromMe")), None)
    if target is None or message_timestamp_seconds(target) == seconds:
        return False
    target["messageTimestamp"] = seconds
    records.sort(key=message_timestamp_seconds)
    return True
