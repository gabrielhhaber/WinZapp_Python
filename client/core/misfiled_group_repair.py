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


async def return_to_groups(db) -> tuple:
    """Move every misfiled row back to its group; (rows by chat they left,
    rows by group they went to).

    A row whose id is already under the group is the same message filed twice:
    the copy under the chat is dropped once the group's copy has taken what only
    this one knows (a transcription, a measured video duration), as
    `merge_or_rename_chat()` does.
    """
    async with db._write_lock:
        conn = await db._ensure_conn()
        marks = " AND ".join("remote_jid NOT LIKE ?" for _ in _NOT_ONE_TO_ONE)
        # `participant` is in clear and a group's messages from others carry it,
        # so it only finds the chats worth a look. The group's messages sent by
        # this account (and its system notices) carry none, so every row of a
        # chat the scan flagged is then read, not only the flagged ones.
        cursor = await conn.execute(
            "SELECT DISTINCT remote_jid FROM messages "
            f"WHERE participant != '' AND {marks}",
            _NOT_ONE_TO_ONE,
        )
        suspects = [r["remote_jid"] for r in await cursor.fetchall()]
        candidates = []
        for chat_jid in suspects:
            cursor = await conn.execute(
                "SELECT message_id, message_json FROM messages WHERE remote_jid=?",
                (chat_jid,))
            for row in await cursor.fetchall():
                record = db._decrypt_json(row["message_json"])
                group = misfiled_target(record, chat_jid)
                if group:
                    candidates.append((chat_jid, group, row["message_id"], record))
        if not candidates:
            return {}, {}
        cursor = await conn.execute("SELECT jid FROM chats")
        known = {r["jid"] for r in await cursor.fetchall()}
        left: dict = {}
        arrived: dict = {}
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
                left[chat_jid] = left.get(chat_jid, 0) + 1
                arrived[group] = arrived.get(group, 0) + 1
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        return left, arrived


def refresh_after_return(main_window, left: dict, arrived: dict) -> None:
    """Redo the preview and sort time of each chat that gave rows back (read
    from the chats table, it may show a group message) and of each group that
    got some (its newest message may be one of them)."""
    chats = getattr(main_window, "chats", {})
    for chat_jid in [*left, *arrived]:
        if chat_jid in chats:
            main_window._recompute_chat_last_message(chat_jid)
    if left or arrived:
        main_window._schedule_save()


#: Metadata key: a run found nothing left to give back. Nothing files a group's
#: rows under a 1:1 chat since #1039, so later launches skip the scan, which
#: reads and decrypts every row of every suspect chat (about a second, measured
#: on a 389-chat account, before the window shows).
DONE_KEY = "misfiled_group_repair_done"


def run_at_startup(main_window) -> tuple:
    """The startup call: never raises (it runs inside `__init__`), logs counts only.

    Skipped once a run found nothing, except on a launch that merged another
    copy of the account into this one (`_account_merged_this_start`): the copy
    may come from before #1039 and bring misfiled rows with it.
    """
    db = main_window.db
    if not getattr(main_window, "_account_merged_this_start", False):
        try:
            if db.get_metadata(DONE_KEY) == "1":
                return {}, {}
        except Exception as exc:
            log.warning("[misfiled-groups] could not read the done mark: %s",
                        type(exc).__name__)
    try:
        moved = db.return_misfiled_group_messages()
    except Exception as exc:
        log.warning("[misfiled-groups] repair skipped: %s", type(exc).__name__)
        return {}, {}
    left, arrived = moved
    if left:
        log.info("[misfiled-groups] gave %d message(s) of %d chat(s) back to %d group(s)",
                 sum(left.values()), len(left), len(arrived))
    else:
        try:
            db.set_metadata(DONE_KEY, "1")
        except Exception as exc:
            log.warning("[misfiled-groups] could not write the done mark: %s",
                        type(exc).__name__)
    return left, arrived
