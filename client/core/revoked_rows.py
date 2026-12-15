"""A message deleted for everyone is stored on every row that holds it.

The messages table is keyed by (message_id, remote_jid) and a chat's rows can
sit under another spelling of its JID than the one a revoke event carries
(``@c.us`` versus ``@s.whatsapp.net``, or the ``@lid`` of a merged chat).
Writing the tombstone under the event's JID alone left the row with the
original content untouched, and it came back when the conversation was
reopened. The tombstone is written over each row that already holds the
message; a new row is made only when no alias holds it.
"""


from core.star_storage import preserve_stars


def revoke_candidate_jids(db, remote_jid: str, aliases) -> list[str]:
    """*remote_jid* first, then every alias, each with its @c.us/@s.whatsapp.net
    counterpart, without repeats."""
    ordered = [remote_jid, *sorted(a for a in aliases if a and a != remote_jid)]
    out: list[str] = []
    for jid in ordered:
        for variant in db._jid_variants(jid):
            if variant not in out:
                out.append(variant)
    return out


async def persist_revoked_message(db, jids: list[str], msg: dict) -> None:
    """Write the tombstone *msg* over every row of its id under *jids*; under
    ``jids[0]`` when none holds it."""
    mid = (msg.get("key") or {}).get("id") or ""
    if not mid or not jids:
        return
    async with db._write_lock:
        conn = await db._ensure_conn()
        marks = ",".join("?" for _ in jids)
        cursor = await conn.execute(
            f"SELECT remote_jid FROM messages WHERE message_id = ? "
            f"AND remote_jid IN ({marks})",
            (mid, *jids),
        )
        holders = [row["remote_jid"] for row in await cursor.fetchall()] or [jids[0]]
        for jid in holders:
            kept = (await preserve_stars(db, conn, jid, [msg]))[0]
            kept = await db._with_known_local_fields(conn, jid, kept)
            values = db._build_message_values(jid, kept)
            if values is None:
                continue
            await conn.execute(
                """INSERT OR REPLACE INTO messages
                   (message_id, remote_jid, from_me, participant,
                    message_type, message_json, timestamp, status, starred)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                values,
            )
        await conn.commit()
