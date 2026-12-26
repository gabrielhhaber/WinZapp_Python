"""One page of a chat's stored messages in time order, for the chat export
(core/chat_export.py)."""


async def export_page(manager, remote_jid, place, end, limit):
    """[(timestamp, message_id, message_json)] of the *limit* records kept under
    *remote_jid* from *place* (time, id) on, that one included, before *end*
    (None: to the newest), oldest first and still encrypted.

    The place is a key, not an OFFSET, so the last page of a long chat costs
    what the first one does; ``timestamp >= ?`` is what idx_msgs_jid_ts
    answers. One address at a time: over several, SQLite would sort the whole
    chat again for each page."""
    conn = await manager._ensure_conn()
    stamp, message_id = place
    sql = ("SELECT timestamp, message_id, message_json FROM messages "
           "WHERE remote_jid = ? AND timestamp >= ? AND (timestamp > ? OR message_id >= ?)")
    values = [remote_jid, int(stamp), int(stamp), str(message_id)]
    if end is not None:
        sql += " AND timestamp < ?"
        values.append(int(end))
    sql += " ORDER BY timestamp, message_id LIMIT ?"
    values.append(int(limit))
    cursor = await conn.execute(sql, values)
    return [tuple(row) for row in await cursor.fetchall()]
