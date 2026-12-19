"""Reader for Android WhatsApp databases (``msgstore.db`` or ``.crypt15``)."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import urllib.parse
from typing import Callable, Iterable

from core.local_history_import.android_crypt15 import SQLITE_MAGIC, decrypt_crypt15
from core.local_history_import.jid_normalize import (
    clean_imported_name,
    deterministic_message_id,
    normalize_jid,
    safe_subpath,
)
from core.local_history_import.models import (
    CountedIterable,
    ImportedChat,
    ImportedContact,
    ImportedMediaRef,
    ImportedMessage,
    LocalImportError,
)

# Android message_type mapping (modern & legacy WhatsApp values)
_ANDROID_TYPES = {
    0: ("conversation", ""),
    1: ("imageMessage", "image"),
    2: ("audioMessage", "audio"),
    3: ("videoMessage", "video"),
    4: ("contactMessage", ""),
    5: ("locationMessage", ""),
    9: ("documentMessage", "document"),
    13: ("videoMessage", "video"),  # GIF
    16: ("liveLocationMessage", ""),
    20: ("stickerMessage", "sticker"),
}


def _open_sqlite_readonly(path: str) -> sqlite3.Connection:
    abs_path = os.path.abspath(path).replace("\\", "/")
    encoded = urllib.parse.quote(abs_path, safe="/:")
    for params in ("mode=ro", "mode=ro&immutable=1"):
        try:
            return sqlite3.connect(f"file:{encoded}?{params}", uri=True)
        except sqlite3.Error:
            continue
    return sqlite3.connect(path)


def _is_sqlite_file(path: str) -> bool:
    try:
        with open(path, "rb") as stream:
            return stream.read(16) == SQLITE_MAGIC
    except OSError:
        return False


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}


def _resolve_android_media_dir(source_path: str, explicit_media_dir: str) -> str:
    if explicit_media_dir and os.path.isdir(explicit_media_dir):
        return explicit_media_dir
    src_dir = os.path.dirname(os.path.abspath(source_path))
    for candidate in (
        os.path.join(src_dir, "Media"),
        os.path.join(os.path.dirname(src_dir), "Media"),
    ):
        if os.path.isdir(candidate):
            return candidate
    return ""


def _read_disk_bytes(path: str) -> bytes | None:
    try:
        with open(path, "rb") as stream:
            return stream.read()
    except OSError:
        return None


def _resolve_media_file(media_dir: str, rel_path: str) -> str:
    if not media_dir or not rel_path:
        return ""
    cleaned = rel_path.replace("\\", "/").lstrip("/")
    candidates = [cleaned]
    if cleaned.startswith("Media/"):
        candidates.append(cleaned[len("Media/"):])
    elif os.path.basename(media_dir).lower() != "media":
        candidates.append(f"Media/{cleaned}")
    for rel in candidates:
        found = safe_subpath(media_dir, rel)
        if found:
            return found
    return ""


def _build_media_ref(
    raw_type: int,
    rel_path: str,
    mime: str,
    file_size: int,
    duration: int,
    is_ptt: bool,
    media_dir: str,
) -> ImportedMediaRef | None:
    if raw_type not in (1, 2, 3, 9, 13, 20):
        return None
    _mtype, kind = _ANDROID_TYPES[raw_type]
    disk_path = _resolve_media_file(media_dir, rel_path)
    loader: Callable[[], bytes | None] | None = (
        (lambda p=disk_path: _read_disk_bytes(p)) if disk_path else None
    )
    size = max(0, int(file_size or 0))
    if size <= 0 and disk_path:
        try:
            size = os.path.getsize(disk_path)
        except OSError:
            size = 0
    return ImportedMediaRef(
        kind=kind,
        mimetype=mime or "",
        filename=os.path.basename(rel_path) if rel_path else "",
        file_size=size,
        duration=duration,
        is_ptt=is_ptt,
        is_gif=(raw_type == 13),
        source_path=disk_path or rel_path,
        loader=loader,
    )


def _read_modern_android(conn: sqlite3.Connection, media_dir: str):
    chat_cols = _table_columns(conn, "chat")
    msg_cols = _table_columns(conn, "message")
    jid_cols = _table_columns(conn, "jid")
    has_media = _table_exists(conn, "message_media")
    media_cols = _table_columns(conn, "message_media") if has_media else set()
    has_quoted = _table_exists(conn, "message_quoted")
    quoted_cols = _table_columns(conn, "message_quoted") if has_quoted else set()
    has_loc = _table_exists(conn, "message_location")
    loc_cols = _table_columns(conn, "message_location") if has_loc else set()
    has_vcard = _table_exists(conn, "message_vcard")
    vcard_cols = _table_columns(conn, "message_vcard") if has_vcard else set()

    lid_mappings: dict[str, str] = {}
    if _table_exists(conn, "jid_map"):
        jm_cols = _table_columns(conn, "jid_map")
        if {"lid_row_id", "jid_row_id"}.issubset(jm_cols):
            for l_raw, p_raw in conn.execute(
                "SELECT lj.raw_string, pj.raw_string FROM jid_map jm "
                "JOIN jid lj ON jm.lid_row_id = lj._id "
                "JOIN jid pj ON jm.jid_row_id = pj._id"
            ):
                lid = normalize_jid(l_raw or "")
                phone = normalize_jid(p_raw or "")
                if lid.endswith("@lid") and phone.endswith("@s.whatsapp.net"):
                    lid_mappings[lid] = phone

    chats: list[ImportedChat] = []
    contacts: dict[str, ImportedContact] = {}
    raw_sel = "j.raw_string" if "raw_string" in jid_cols else "''"
    subj_sel = "c.subject" if "subject" in chat_cols else "''"
    arch_sel = "COALESCE(c.archived, 0)" if "archived" in chat_cols else "0"
    for row in conn.execute(
        f"SELECT c._id AS cid, {raw_sel} AS raw_jid, {subj_sel} AS subj, {arch_sel} AS arch "
        "FROM chat c LEFT JOIN jid j ON c.jid_row_id = j._id"
    ):
        jid = normalize_jid(str(row["raw_jid"] or ""))
        if not jid:
            continue
        is_group = jid.endswith("@g.us")
        name = clean_imported_name(str(row["subj"] or ""), is_group=is_group)
        chats.append(ImportedChat(
            jid=jid,
            name=name,
            push_name="",
            is_group=is_group,
            archived=bool(row["arch"]),
        ))
        if not is_group and name:
            contacts[jid] = ImportedContact(jid=jid, name=name)

    media_join = ""
    media_sel = "'' AS fpath, '' AS mime, 0 AS fsize, 0 AS mdur, '' AS mcap"
    if has_media and "message_row_id" in media_cols:
        media_join = "LEFT JOIN message_media mm ON m._id = mm.message_row_id"
        fp = "COALESCE(mm.file_path, '')" if "file_path" in media_cols else "''"
        mt = "COALESCE(mm.mime_type, '')" if "mime_type" in media_cols else "''"
        fs = "COALESCE(mm.file_size, 0)" if "file_size" in media_cols else (
            "COALESCE(mm.file_length, 0)" if "file_length" in media_cols else "0"
        )
        md = "COALESCE(mm.media_duration, 0)" if "media_duration" in media_cols else "0"
        mc = "COALESCE(mm.media_caption, '')" if "media_caption" in media_cols else "''"
        media_sel = f"{fp} AS fpath, {mt} AS mime, {fs} AS fsize, {md} AS mdur, {mc} AS mcap"

    loc_join = ""
    loc_sel = "NULL AS lat, NULL AS lng, '' AS loc_name"
    if has_loc and "message_row_id" in loc_cols:
        loc_join = "LEFT JOIN message_location ml ON m._id = ml.message_row_id"
        la = "ml.latitude" if "latitude" in loc_cols else "NULL"
        ln = "ml.longitude" if "longitude" in loc_cols else "NULL"
        pn = "COALESCE(ml.place_name, '')" if "place_name" in loc_cols else "''"
        loc_sel = f"{la} AS lat, {ln} AS lng, {pn} AS loc_name"

    vc_join = ""
    vc_sel = "'' AS vcard_txt"
    if has_vcard and "message_row_id" in vcard_cols:
        vc_join = "LEFT JOIN message_vcard mv ON m._id = mv.message_row_id"
        vt = "COALESCE(mv.vcard, '')" if "vcard" in vcard_cols else "''"
        vc_sel = f"{vt} AS vcard_txt"

    q_join = ""
    q_sel = "'' AS q_id, '' AS q_text"
    if has_quoted and "message_row_id" in quoted_cols:
        q_join = "LEFT JOIN message_quoted mq ON m._id = mq.message_row_id"
        qi = "COALESCE(mq.key_id, '')" if "key_id" in quoted_cols else "''"
        qt = "COALESCE(mq.text_data, '')" if "text_data" in quoted_cols else "''"
        q_sel = f"{qi} AS q_id, {qt} AS q_text"

    origin_col = "COALESCE(m.origin, 0)" if "origin" in msg_cols else "0"
    starred_col = "COALESCE(m.starred, 0)" if "starred" in msg_cols else "0"
    key_id_col = "COALESCE(m.key_id, '')" if "key_id" in msg_cols else "''"
    text_col = "COALESCE(m.text_data, '')" if "text_data" in msg_cols else "''"
    sender_join = "LEFT JOIN jid sj ON m.sender_jid_row_id = sj._id" if "sender_jid_row_id" in msg_cols else ""
    sender_sel = "COALESCE(sj.raw_string, '')" if "sender_jid_row_id" in msg_cols else "''"
    subj_sel_msg = "COALESCE(c.subject, '')" if "subject" in chat_cols else "''"

    rows = conn.execute(f"""
        SELECT
            m._id AS pk,
            {key_id_col} AS key_id,
            COALESCE(cj.raw_string, '') AS chat_jid,
            {subj_sel_msg} AS chat_name,
            {sender_sel} AS sender_jid,
            COALESCE(m.from_me, 0) AS from_me,
            COALESCE(m.message_type, 0) AS msg_type,
            {text_col} AS text_data,
            COALESCE(m.timestamp, 0) AS ts,
            {starred_col} AS starred,
            {origin_col} AS origin,
            {media_sel},
            {loc_sel},
            {vc_sel},
            {q_sel}
        FROM message m
        JOIN chat c ON m.chat_row_id = c._id
        JOIN jid cj ON c.jid_row_id = cj._id
        {sender_join}
        {media_join}
        {loc_join}
        {vc_join}
        {q_join}
        ORDER BY m.timestamp ASC, m._id ASC
    """).fetchall()

    chat_name_map = {c.jid: c.name for c in chats}

    def _iter() -> Iterable[ImportedMessage]:
        for row in rows:
            chat_jid = normalize_jid(str(row["chat_jid"] or ""))
            if not chat_jid:
                continue
            raw_type = int(row["msg_type"] or 0)
            if raw_type not in _ANDROID_TYPES:
                continue
            from_me = bool(row["from_me"])
            is_group = chat_jid.endswith("@g.us")
            sender_jid = normalize_jid(str(row["sender_jid"] or "")) if not from_me else ""
            if not is_group and not from_me and not sender_jid:
                sender_jid = chat_jid
            ts_raw = int(row["ts"] or 0)
            ts = ts_raw // 1000 if ts_raw > 1_000_000_000_000 else ts_raw
            text_data = str(row["text_data"] or "")
            caption = str(row["mcap"] or "") or (text_data if raw_type != 0 else "")
            msg_id = str(row["key_id"] or "").strip()
            if not msg_id:
                msg_id = deterministic_message_id(
                    chat_jid, ts, from_me, sender_jid,
                    f"{raw_type}:{(text_data or caption)[:80]}", seq=int(row["pk"]),
                )
            fpath = str(row["fpath"] or "")
            mime = str(row["mime"] or "")
            is_ptt = (raw_type == 2) and (int(row["origin"] or 0) == 1 or "Voice Notes" in fpath or "opus" in mime)
            dur_raw = int(row["mdur"] or 0)
            dur_sec = dur_raw // 1000 if dur_raw > 10_000 else dur_raw

            yield ImportedMessage(
                chat_jid=chat_jid,
                chat_name=str(row["chat_name"] or chat_name_map.get(chat_jid, "")),
                is_group=is_group,
                msg_id=msg_id,
                from_me=from_me,
                participant_jid=sender_jid,
                participant_name="",
                timestamp=ts,
                message_type=_ANDROID_TYPES[raw_type][0],
                text=text_data if raw_type == 0 else "",
                caption=caption if raw_type != 0 else "",
                starred=bool(row["starred"]),
                quoted_id=str(row["q_id"] or ""),
                quoted_text=str(row["q_text"] or ""),
                latitude=float(row["lat"]) if row["lat"] is not None else None,
                longitude=float(row["lng"]) if row["lng"] is not None else None,
                location_name=str(row["loc_name"] or ""),
                vcard_name=text_data if raw_type == 4 else "",
                vcard_text=str(row["vcard_txt"] or ""),
                media=_build_media_ref(
                    raw_type,
                    fpath,
                    mime,
                    int(row["fsize"] or 0),
                    dur_sec,
                    is_ptt,
                    media_dir,
                ),
            )

    return chats, list(contacts.values()), lid_mappings, CountedIterable(_iter(), total=len(rows)), []


def _read_legacy_android(conn: sqlite3.Connection, media_dir: str):
    cols = _table_columns(conn, "messages")
    chats_map: dict[str, ImportedChat] = {}
    if _table_exists(conn, "chat_list"):
        cl_cols = _table_columns(conn, "chat_list")
        subj = "COALESCE(subject, '')" if "subject" in cl_cols else "''"
        arch = "COALESCE(archived, 0)" if "archived" in cl_cols else "0"
        for row in conn.execute(f"SELECT key_remote_jid, {subj} AS s, {arch} AS a FROM chat_list"):
            jid = normalize_jid(str(row["key_remote_jid"] or ""))
            if jid:
                is_group = jid.endswith("@g.us")
                chats_map[jid] = ImportedChat(
                    jid=jid,
                    name=clean_imported_name(str(row["s"] or ""), is_group=is_group),
                    is_group=is_group,
                    archived=bool(row["a"]),
                )

    m_name = "COALESCE(media_name, '')" if "media_name" in cols else "''"
    m_mime = "COALESCE(media_mime_type, '')" if "media_mime_type" in cols else "''"
    m_cap = "COALESCE(media_caption, '')" if "media_caption" in cols else "''"
    m_size = "COALESCE(media_size, 0)" if "media_size" in cols else "0"
    m_dur = "COALESCE(media_duration, 0)" if "media_duration" in cols else "0"
    rem_res = "COALESCE(remote_resource, '')" if "remote_resource" in cols else "''"

    rows = conn.execute(f"""
        SELECT _id, key_remote_jid, key_from_me, key_id, data, timestamp,
               COALESCE(media_wa_type, 0) AS mtype,
               {m_mime} AS mime, {m_cap} AS cap, {m_name} AS fname,
               {m_size} AS fsize, {m_dur} AS dur, {rem_res} AS rr
        FROM messages
        ORDER BY timestamp ASC, _id ASC
    """).fetchall()

    messages: list[ImportedMessage] = []
    for row in rows:
        jid = normalize_jid(str(row["key_remote_jid"] or ""))
        if not jid:
            continue
        if jid not in chats_map:
            chats_map[jid] = ImportedChat(jid=jid, is_group=jid.endswith("@g.us"))
        raw_type = int(row["mtype"] or 0)
        if raw_type not in _ANDROID_TYPES:
            continue
        from_me = bool(row["key_from_me"])
        ts_raw = int(row["timestamp"] or 0)
        ts = ts_raw // 1000 if ts_raw > 1_000_000_000_000 else ts_raw
        data_text = str(row["data"] or "")
        cap = str(row["cap"] or "")
        msg_id = str(row["key_id"] or "").strip() or deterministic_message_id(
            jid, ts, from_me, "", f"{raw_type}:{data_text[:80]}", seq=int(row["_id"]),
        )
        sender_jid = normalize_jid(str(row["rr"] or "")) if (jid.endswith("@g.us") and not from_me) else ""
        if not jid.endswith("@g.us") and not from_me:
            sender_jid = jid

        messages.append(ImportedMessage(
            chat_jid=jid,
            chat_name=chats_map[jid].name,
            is_group=jid.endswith("@g.us"),
            msg_id=msg_id,
            from_me=from_me,
            participant_jid=sender_jid,
            participant_name="",
            timestamp=ts,
            message_type=_ANDROID_TYPES[raw_type][0],
            text=data_text if raw_type == 0 else "",
            caption=cap if raw_type != 0 else "",
            media=_build_media_ref(
                raw_type,
                str(row["fname"] or ""),
                str(row["mime"] or ""),
                int(row["fsize"] or 0),
                int(row["dur"] or 0),
                is_ptt=(raw_type == 2),
                media_dir=media_dir,
            ),
        ))

    contacts = [
        ImportedContact(jid=c.jid, name=c.name)
        for c in chats_map.values() if not c.is_group and c.name
    ]
    return list(chats_map.values()), contacts, {}, CountedIterable(iter(messages), total=len(messages)), []


def open_android_source(source_path: str, hex_key: str = "", media_dir: str = ""):
    """Open an Android ``msgstore.db`` or ``.crypt15`` backup."""
    if not source_path or not os.path.isfile(source_path):
        raise LocalImportError("source_not_found")

    resolved_media_dir = _resolve_android_media_dir(source_path, media_dir)
    tempdir: tempfile.TemporaryDirectory | None = None
    db_path = source_path

    if source_path.lower().endswith(".crypt15") or not _is_sqlite_file(source_path):
        if not hex_key or not hex_key.strip():
            raise LocalImportError("key_required")
        tempdir = tempfile.TemporaryDirectory(prefix="winzapp-android-db-")
        db_path = os.path.join(tempdir.name, "msgstore.db")
        try:
            decrypt_crypt15(source_path, db_path, hex_key)
        except Exception:
            tempdir.cleanup()
            raise

    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        if tempdir is not None:
            tempdir.cleanup()
        raise LocalImportError("corrupt_source") from exc

    try:
        if _table_exists(conn, "message") and _table_exists(conn, "chat") and _table_exists(conn, "jid"):
            chats, contacts, lids, msgs_iter, warnings = _read_modern_android(conn, resolved_media_dir)
        elif _table_exists(conn, "messages"):
            chats, contacts, lids, msgs_iter, warnings = _read_legacy_android(conn, resolved_media_dir)
        else:
            raise LocalImportError("unsupported_format")
    except Exception:
        conn.close()
        if tempdir is not None:
            tempdir.cleanup()
        raise

    def _cleanup() -> None:
        conn.close()
        if tempdir is not None:
            tempdir.cleanup()

    return chats, contacts, lids, CountedIterable(msgs_iter, total=len(msgs_iter), on_close=_cleanup), warnings


def summarize_android_chats(
    source_path: str,
    hex_key: str = "",
) -> tuple[list[tuple[ImportedChat, int, int]], list[ImportedContact], dict[str, str]]:
    """Fast SQLite GROUP BY summary of chats in an Android ``msgstore.db`` or ``.crypt15``."""
    if not source_path or not os.path.isfile(source_path):
        raise LocalImportError("source_not_found")

    tempdir: tempfile.TemporaryDirectory | None = None
    db_path = source_path

    if source_path.lower().endswith(".crypt15") or not _is_sqlite_file(source_path):
        if not hex_key or not hex_key.strip():
            raise LocalImportError("key_required")
        tempdir = tempfile.TemporaryDirectory(prefix="winzapp-android-db-")
        db_path = os.path.join(tempdir.name, "msgstore.db")
        try:
            decrypt_crypt15(source_path, db_path, hex_key)
        except Exception:
            tempdir.cleanup()
            raise

    try:
        conn = _open_sqlite_readonly(db_path)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        if tempdir is not None:
            tempdir.cleanup()
        raise LocalImportError("corrupt_source") from exc

    try:
        if _table_exists(conn, "message") and _table_exists(conn, "chat") and _table_exists(conn, "jid"):
            chat_cols = _table_columns(conn, "chat")
            msg_cols = _table_columns(conn, "message")
            jid_cols = _table_columns(conn, "jid")
            if "chat_row_id" not in msg_cols:
                raise LocalImportError("unsupported_format")

            lid_mappings: dict[str, str] = {}
            if _table_exists(conn, "jid_map"):
                jm_cols = _table_columns(conn, "jid_map")
                if {"lid_row_id", "jid_row_id"}.issubset(jm_cols):
                    for l_raw, p_raw in conn.execute(
                        "SELECT lj.raw_string, pj.raw_string FROM jid_map jm "
                        "JOIN jid lj ON jm.lid_row_id = lj._id "
                        "JOIN jid pj ON jm.jid_row_id = pj._id"
                    ):
                        lid = normalize_jid(l_raw or "")
                        phone = normalize_jid(p_raw or "")
                        if lid.endswith("@lid") and phone.endswith("@s.whatsapp.net"):
                            lid_mappings[lid] = phone

            chat_by_id: dict[int, ImportedChat] = {}
            contacts: dict[str, ImportedContact] = {}
            raw_sel = "j.raw_string" if "raw_string" in jid_cols else "''"
            subj_sel = "c.subject" if "subject" in chat_cols else "''"
            arch_sel = "COALESCE(c.archived, 0)" if "archived" in chat_cols else "0"
            for row in conn.execute(
                f"SELECT c._id AS cid, {raw_sel} AS raw_jid, {subj_sel} AS subj, {arch_sel} AS arch "
                "FROM chat c LEFT JOIN jid j ON c.jid_row_id = j._id"
            ):
                jid = normalize_jid(str(row["raw_jid"] or ""))
                if not jid:
                    continue
                is_group = jid.endswith("@g.us")
                name = clean_imported_name(str(row["subj"] or ""), is_group=is_group)
                chat = ImportedChat(
                    jid=jid,
                    name=name,
                    push_name="",
                    is_group=is_group,
                    archived=bool(row["arch"]),
                )
                chat_by_id[int(row["cid"])] = chat
                if not is_group and name:
                    contacts[jid] = ImportedContact(jid=jid, name=name)

            ts_expr = "MAX(timestamp)" if "timestamp" in msg_cols else "0"
            if "message_type" in msg_cols:
                agg_sql = (
                    f"SELECT chat_row_id, COUNT(*), {ts_expr} "
                    "FROM message "
                    "WHERE message_type IN (0, 1, 2, 3, 4, 5, 9, 13, 16, 20) "
                    "GROUP BY chat_row_id"
                )
            else:
                agg_sql = (
                    f"SELECT chat_row_id, COUNT(*), {ts_expr} "
                    "FROM message "
                    "GROUP BY chat_row_id"
                )
            chat_stats: list[tuple[ImportedChat, int, int]] = []
            for cid, count, max_ts in conn.execute(agg_sql):
                if cid is None or not count:
                    continue
                chat = chat_by_id.get(int(cid))
                if chat is None:
                    continue
                ts_raw = int(max_ts or 0)
                ts = ts_raw // 1000 if ts_raw > 1_000_000_000_000 else max(0, ts_raw)
                chat_stats.append((chat, int(count), ts))
            return chat_stats, list(contacts.values()), lid_mappings

        if _table_exists(conn, "messages"):
            chats_map: dict[str, ImportedChat] = {}
            if _table_exists(conn, "chat_list"):
                cl_cols = _table_columns(conn, "chat_list")
                subj_sel = "subject" if "subject" in cl_cols else "''"
                arch_sel = "COALESCE(archived, 0)" if "archived" in cl_cols else "0"
                for row in conn.execute(
                    f"SELECT key_remote_jid AS jid, {subj_sel} AS subj, {arch_sel} AS arch FROM chat_list"
                ):
                    jid = normalize_jid(str(row["jid"] or ""))
                    if not jid:
                        continue
                    is_group = jid.endswith("@g.us")
                    chats_map[jid] = ImportedChat(
                        jid=jid,
                        name=clean_imported_name(str(row["subj"] or ""), is_group=is_group),
                        is_group=is_group,
                        archived=bool(row["arch"]),
                    )

            m_cols = _table_columns(conn, "messages")
            if "key_remote_jid" not in m_cols:
                raise LocalImportError("unsupported_format")
            ts_expr = "MAX(timestamp)" if "timestamp" in m_cols else "0"
            if "media_wa_type" in m_cols:
                agg_sql = (
                    f"SELECT key_remote_jid, COUNT(*), {ts_expr} "
                    "FROM messages "
                    "WHERE media_wa_type IN (0, 1, 2, 3, 4, 5, 9, 13, 16, 20) "
                    "GROUP BY key_remote_jid"
                )
            else:
                agg_sql = (
                    f"SELECT key_remote_jid, COUNT(*), {ts_expr} "
                    "FROM messages "
                    "GROUP BY key_remote_jid"
                )
            chat_stats = []
            for raw_jid, count, max_ts in conn.execute(agg_sql):
                if not count:
                    continue
                jid = normalize_jid(str(raw_jid or ""))
                if not jid:
                    continue
                chat = chats_map.get(jid) or ImportedChat(jid=jid, is_group=jid.endswith("@g.us"))
                ts_raw = int(max_ts or 0)
                ts = ts_raw // 1000 if ts_raw > 1_000_000_000_000 else max(0, ts_raw)
                chat_stats.append((chat, int(count), ts))
            contacts_list = [
                ImportedContact(jid=c.jid, name=c.name)
                for c in chats_map.values() if not c.is_group and c.name
            ]
            return chat_stats, contacts_list, {}

        raise LocalImportError("unsupported_format")
    finally:
        conn.close()
        if tempdir is not None:
            tempdir.cleanup()
