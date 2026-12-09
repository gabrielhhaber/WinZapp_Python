"""Give back to an old-style group the messages a 1:1 chat took from it.

Before #1039, `deduplicate_chats()` mistook a group whose id has a hyphen
("<phone>-<timestamp>@g.us") for a copy of the self-chat and merged it into
it on every launch (issue #976). The fix stops new merges, but
`merge_or_rename_chat()` had already moved the group's rows in messages.db
under the self-chat, so the group's older messages stayed in "Messages to
myself". The rows kept their own `key.remoteJid` (the group), which is what
tells them apart: a 1:1 chat never holds a record that names a group.

Only a hyphenated group id counts as a mark, the same rule the two detectors
use (`core.group_jid`); a record of the self-chat artifact ("<my phone>@g.us")
that was redirected on purpose is left alone. A group that has no chat row any
more is left alone too: moving rows under a chat nothing shows would hide them.

Run before the chats are loaded, so the loaded chats are already right.
"""
import logging

from core.group_jid import is_legacy_hyphenated_group
from core.transcription.stored import fold_transcription

log = logging.getLogger(__name__)

# 1:1 chats only: a group, a status or a channel never holds these rows.
_NOT_ONE_TO_ONE = ("%@g.us", "%@broadcast", "%@newsletter")


def misfiled_target(record, chat_jid: str) -> str:
    """The hyphenated group a *record* stored under *chat_jid* belongs to, or ""."""
    if not isinstance(record, dict) or not chat_jid or chat_jid.endswith("@g.us"):
        return ""
    group = (record.get("key") or {}).get("remoteJid", "")
    if is_legacy_hyphenated_group(group) and group != chat_jid:
        return group
    return ""


async def return_to_groups(db) -> dict:
    """Move every misfiled row back to its group; {chat jid: rows moved or dropped}.

    A row whose id is already under the group is the same message filed twice:
    the copy under the chat is dropped once the group's copy has taken what only
    this one knows (a transcription, a measured video duration), as
    `merge_or_rename_chat()` does.
    """
    async with db._write_lock:
        conn = await db._ensure_conn()
        marks = " AND ".join("remote_jid NOT LIKE ?" for _ in _NOT_ONE_TO_ONE)
        # `participant` is in clear and a group's messages always carry it, so
        # only those rows are decrypted, not every message of every chat.
        cursor = await conn.execute(
            "SELECT message_id, remote_jid, message_json FROM messages "
            f"WHERE participant != '' AND {marks}",
            _NOT_ONE_TO_ONE,
        )
        candidates = []
        for row in await cursor.fetchall():
            record = db._decrypt_json(row["message_json"])
            group = misfiled_target(record, row["remote_jid"])
            if group:
                candidates.append((row["remote_jid"], group, row["message_id"], record))
        if not candidates:
            return {}
        cursor = await conn.execute("SELECT jid FROM chats")
        known = {r["jid"] for r in await cursor.fetchall()}
        moved: dict = {}
        try:
            for chat_jid, group, mid, record in candidates:
                if group not in known:
                    continue
                dst = await db._stored_message(conn, group, mid)
                if dst is None:
                    await conn.execute(
                        "UPDATE messages SET remote_jid=? WHERE remote_jid=? AND message_id=?",
                        (group, chat_jid, mid))
                else:
                    if db._carries_local_fields(record):
                        merged = dst
                        if db._video_wants_stored_duration(dst):
                            merged = db._with_known_video_duration(dst, record)
                        changed = merged is not dst
                        if fold_transcription(merged, record):
                            changed = True
                        if changed:
                            await conn.execute(
                                "UPDATE messages SET message_json=? "
                                "WHERE remote_jid=? AND message_id=?",
                                (db._encrypt_json(merged), group, mid))
                    await conn.execute(
                        "DELETE FROM messages WHERE remote_jid=? AND message_id=?",
                        (chat_jid, mid))
                moved[chat_jid] = moved.get(chat_jid, 0) + 1
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        return moved


def refresh_after_return(main_window, moved: dict) -> None:
    """Redo the preview and sort time of each chat that gave rows back (they
    were read from the chats table, and may be a group message)."""
    for chat_jid in moved:
        if chat_jid in getattr(main_window, "chats", {}):
            main_window._recompute_chat_last_message(chat_jid)
    if moved:
        main_window._schedule_save()


def run_at_startup(main_window) -> dict:
    """The startup call: never raises (it runs inside `__init__`), logs counts only."""
    try:
        moved = main_window.db.return_misfiled_group_messages()
    except Exception as exc:
        log.warning("[misfiled-groups] repair skipped: %s", type(exc).__name__)
        return {}
    if moved:
        log.info("[misfiled-groups] gave %d message(s) of %d chat(s) back to their groups",
                 sum(moved.values()), len(moved))
    return moved
