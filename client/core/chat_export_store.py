"""One page of a chat's stored messages in time order, for the chat export
(core/chat_export.py)."""


def _better_copy(others):
    """SQL: whether one of the *others* addresses holds a copy of the row that
    counts before it. A message taken back counts before its text, a decrypted
    one before its placeholder, then the newest, as the conversation keeps it."""
    def place(table):
        return (f"(CASE {table}.message_type WHEN 'protocolMessage' THEN 2 WHEN 'ciphertext' THEN 0 "
                f"ELSE 1 END, {table}.timestamp, {table}.remote_jid)")
    return ("EXISTS (SELECT 1 FROM messages AS other WHERE other.message_id = messages.message_id "
            f"AND other.remote_jid IN ({','.join('?' * len(others))}) AND {place('other')} > {place('messages')})")


async def export_page(manager, remote_jid, place, end, limit, others=()):
    """[(timestamp, message_id, message_json, superseded)] of the *limit* records kept under
    *remote_jid* from *place* (time, id) on, that one included, before *end*
    (None: to the newest), oldest first and still encrypted. *superseded* is
    true for a row whose message has a better copy under one of the *others*
    addresses of the chat; it is answered all the same, being a place too.

    The place is a key, not an OFFSET, so the last page of a long chat costs
    what the first one does; ``timestamp >= ?`` is what idx_msgs_jid_ts
    answers. One address at a time: over several, SQLite would sort the whole
    chat again for each page."""
    conn = await manager._ensure_conn()
    stamp, message_id = place
    others = [jid for jid in others if jid != remote_jid]
    sql = (f"SELECT timestamp, message_id, message_json, {_better_copy(others) if others else 0} FROM messages "
           "WHERE remote_jid = ? AND timestamp >= ? AND (timestamp > ? OR message_id >= ?)")
    values = [*others, remote_jid, int(stamp), int(stamp), str(message_id)]
    if end is not None:
        sql += " AND timestamp < ?"
        values.append(int(end))
    sql += " ORDER BY timestamp, message_id LIMIT ?"
    values.append(int(limit))
    cursor = await conn.execute(sql, values)
    return [tuple(row) for row in await cursor.fetchall()]
