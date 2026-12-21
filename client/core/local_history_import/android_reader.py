"""Reader for Android WhatsApp databases (``msgstore.db`` or ``.crypt15``)."""

from __future__ import annotations

import atexit
import hashlib
import os
import sqlite3
import tempfile
import threading
import time
import urllib.parse
from typing import Callable, Iterable

from core.local_history_import.android_crypt15 import SQLITE_MAGIC, decrypt_crypt15
from core.local_history_import.temp_dirs import ANDROID_DB_PREFIX, decrypted_temp_dir
from core.local_history_import.filters import (
    chat_matches_scope,
    expand_selected_chat_jids,
    media_matches_direction,
)
from core.local_history_import.jid_normalize import (
    clean_imported_name,
    deterministic_message_id,
    normalize_jid,
    resolve_chat_jid,
    safe_subpath,
)
from core.local_history_import.models import (
    CHAT_SCOPE_ALL,
    CHAT_SCOPE_SELECTED,
    CountedIterable,
    ImportedChat,
    ImportedContact,
    ImportedMediaRef,
    ImportedMessage,
    LocalImportError,
    MEDIA_DIRECTION_ALL,
    MEDIA_DIRECTION_RECEIVED,
    MEDIA_DIRECTION_SENT,
    SOURCE_ANDROID_BACKUP,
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

_MEDIA_KIND_TO_ANDROID_TYPES = {
    "image": (1,),
    "audio": (2,),
    "video": (3, 13),
    "document": (9,),
    "sticker": (20,),
}


def _open_sqlite_readonly(path: str) -> sqlite3.Connection:
    abs_path = os.path.abspath(path).replace("\\", "/")
    encoded = urllib.parse.quote(abs_path, safe="/:")
    conn: sqlite3.Connection | None = None
    for params in ("mode=ro", "mode=ro&immutable=1"):
        try:
            conn = sqlite3.connect(f"file:{encoded}?{params}", uri=True)
            break
        except sqlite3.Error:
            continue
    if conn is None:
        conn = sqlite3.connect(path)
    for pragma in (
        "PRAGMA temp_store = MEMORY",
        "PRAGMA cache_size = -65536",
        "PRAGMA mmap_size = 268435456",
    ):
        try:
            conn.execute(pragma)
        except sqlite3.Error:
            pass
    return conn


def _is_sqlite_file(path: str) -> bool:
    try:
        with open(path, "rb") as stream:
            return stream.read(16) == SQLITE_MAGIC
    except OSError:
        return False


_ANDROID_CACHE_LOCK = threading.Lock()
_ANDROID_DECRYPT_CACHE: tuple[tuple[str, int, int, str], tempfile.TemporaryDirectory, str] | None = None


def clear_android_decrypted_db_cache() -> None:
    """Delete any session-cached decrypted Android msgstore.db temp directory."""
    global _ANDROID_DECRYPT_CACHE
    with _ANDROID_CACHE_LOCK:
        entry = _ANDROID_DECRYPT_CACHE
        _ANDROID_DECRYPT_CACHE = None
    if entry is not None:
        try:
            entry[1].cleanup()
        except OSError:
            pass


atexit.register(clear_android_decrypted_db_cache)


def _get_or_decrypt_android_db(source_path: str, hex_key: str) -> str:
    """Return a session-cached decrypted ``msgstore.db`` path for ``.crypt15``."""
    global _ANDROID_DECRYPT_CACHE
    if not hex_key or not hex_key.strip():
        raise LocalImportError("key_required")
    st = os.stat(source_path)
    key_digest = hashlib.sha256(hex_key.strip().encode("utf-8")).hexdigest()
    cache_key = (os.path.normcase(os.path.abspath(source_path)), int(st.st_mtime_ns), int(st.st_size), key_digest)
    with _ANDROID_CACHE_LOCK:
        if _ANDROID_DECRYPT_CACHE is not None:
            old_key, _old_td, old_db = _ANDROID_DECRYPT_CACHE
            if old_key == cache_key and os.path.isfile(old_db):
                return old_db

    td = decrypted_temp_dir(ANDROID_DB_PREFIX)
    db_path = os.path.join(td.name, "msgstore.db")
    try:
        decrypt_crypt15(source_path, db_path, hex_key)
    except Exception:
        td.cleanup()
        raise

    old_entry = None
    with _ANDROID_CACHE_LOCK:
        old_entry = _ANDROID_DECRYPT_CACHE
        _ANDROID_DECRYPT_CACHE = (cache_key, td, db_path)
    if old_entry is not None:
        try:
            old_entry[1].cleanup()
        except OSError:
            pass
    return db_path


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
    *,
    resolve_loader: bool = True,
) -> ImportedMediaRef | None:
    if raw_type not in (1, 2, 3, 9, 13, 20):
        return None
    _mtype, kind = _ANDROID_TYPES[raw_type]
    size = max(0, int(file_size or 0))
    if not resolve_loader:
        return ImportedMediaRef(
            kind=kind,
            mimetype=mime or "",
            filename=os.path.basename(rel_path) if rel_path else "",
            file_size=size,
            duration=duration,
            is_ptt=is_ptt,
            is_gif=(raw_type == 13),
            source_path=rel_path,
            loader=None,
        )
    disk_path = _resolve_media_file(media_dir, rel_path)
    loader: Callable[[], bytes | None] | None = (
        (lambda p=disk_path: _read_disk_bytes(p)) if disk_path else None
    )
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


def _android_ts(raw) -> int:
    if raw is None:
        return 0
    try:
        val = int(raw or 0)
    except (TypeError, ValueError):
        return 0
    if val <= 0:
        return 0
    return val // 1000 if val > 1_000_000_000_000 else val


def _android_date_sql_clauses(
    cols: set[str],
    col_expr: str,
    date_from_ts: int,
    date_to_ts: int,
) -> tuple[list[str], list]:
    """Return SQL clauses on *col_expr* matching both ms and second Unix epochs."""
    if "timestamp" not in cols or (date_from_ts <= 0 and date_to_ts <= 0):
        return [], []
    clauses: list[str] = [f"{col_expr} > 0"]
    params: list[int] = []
    if date_from_ts > 0:
        clauses.append(
            f"(({col_expr} > 1000000000000 AND {col_expr} >= ?) "
            f"OR ({col_expr} <= 1000000000000 AND {col_expr} >= ?))"
        )
        params.extend((int(date_from_ts) * 1000, int(date_from_ts)))
    if date_to_ts > 0:
        to_sec_excl = int(date_to_ts) + 1
        clauses.append(
            f"(({col_expr} > 1000000000000 AND {col_expr} < ?) "
            f"OR ({col_expr} <= 1000000000000 AND {col_expr} <= ?))"
        )
        params.extend((to_sec_excl * 1000, int(date_to_ts)))
    return clauses, params


def _read_modern_android(
    conn: sqlite3.Connection,
    media_dir: str,
    *,
    include_media: bool = True,
    allowed_media_kinds: frozenset[str] | None = None,
    media_direction: str = MEDIA_DIRECTION_ALL,
    chat_scope: str = CHAT_SCOPE_ALL,
    selected_chat_jids=(),
    date_from_ts: int = 0,
    date_to_ts: int = 0,
    existing_chats: set[str] | None = None,
    lid_to_phone: dict[str, str] | None = None,
    for_preview: bool = False,
    cancel_check: Callable[[], bool] | None = None,
):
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
    chat_by_id: dict[int, ImportedChat] = {}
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
        chats.append(chat)
        if not is_group and name:
            contacts[jid] = ImportedContact(jid=jid, name=name)

    type_clause = (
        "message_type IN (0, 1, 2, 3, 4, 5, 9, 13, 16, 20)"
        if "message_type" in msg_cols
        else ""
    )

    def _load_source_stats() -> tuple[int, int, int]:
        agg_where = f"WHERE {type_clause}" if type_clause else ""
        if "timestamp" in msg_cols:
            agg_sql = (
                "SELECT COUNT(*), "
                "MIN(CASE WHEN timestamp > 0 THEN timestamp END), "
                "MAX(CASE WHEN timestamp > 0 THEN timestamp END) "
                f"FROM message {agg_where}"
            )
        else:
            agg_sql = f"SELECT COUNT(*), NULL, NULL FROM message {agg_where}"
        agg_row = conn.execute(agg_sql).fetchone()
        return (
            int(agg_row[0] or 0) if agg_row else 0,
            _android_ts(agg_row[1]) if agg_row else 0,
            _android_ts(agg_row[2]) if agg_row else 0,
        )

    date_clauses, date_params = _android_date_sql_clauses(
        msg_cols, "m.timestamp", date_from_ts, date_to_ts
    )
    has_date_filter = bool(date_from_ts > 0 or date_to_ts > 0)
    has_scope_filter = bool(chat_scope and chat_scope != CHAT_SCOPE_ALL)
    is_filtered = has_scope_filter or has_date_filter

    base_clauses: list[str] = []
    base_params: list = []
    if "message_type" in msg_cols:
        base_clauses.append("m.message_type IN (0, 1, 2, 3, 4, 5, 9, 13, 16, 20)")
    base_clauses.extend(date_clauses)
    base_params.extend(date_params)

    def _check_period_has_matches() -> bool | None:
        if not has_date_filter:
            return None
        p_where = f"WHERE {' AND '.join(base_clauses)}" if base_clauses else ""
        hit = conn.execute(f"SELECT 1 FROM message m {p_where} LIMIT 1", base_params).fetchone()
        return hit is not None

    where_clauses = list(base_clauses)
    params = list(base_params)
    if has_scope_filter and "chat_row_id" in msg_cols:
        known_chats = set(existing_chats or ())
        merged_lids = dict(lid_to_phone or {})
        merged_lids.update(lid_mappings)
        expanded_selected = (
            expand_selected_chat_jids(selected_chat_jids, known_chats, merged_lids)
            if chat_scope == CHAT_SCOPE_SELECTED
            else frozenset()
        )
        matching_ids = [
            int(cid)
            for cid, chat in chat_by_id.items()
            if chat_matches_scope(
                resolve_chat_jid(chat.jid, known_chats, merged_lids),
                bool(chat.is_group or chat.jid.endswith("@g.us")),
                chat_scope,
                expanded_selected,
                SOURCE_ANDROID_BACKUP,
            )
        ]
        if not matching_ids:
            source_msg_count, source_earliest_ts, source_latest_ts = _load_source_stats()
            return (
                chats,
                list(contacts.values()),
                lid_mappings,
                CountedIterable(
                    iter(()),
                    total=0,
                    source_message_count=source_msg_count,
                    source_earliest_ts=source_earliest_ts,
                    source_latest_ts=source_latest_ts,
                    period_has_matches=_check_period_has_matches(),
                ),
                [],
            )
        id_literals = ",".join(str(int(cid)) for cid in matching_ids)
        where_clauses.append(f"m.chat_row_id IN ({id_literals})")

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    count_row = conn.execute(f"SELECT COUNT(*) FROM message m {where_sql}", params).fetchone()
    total_rows = int(count_row[0] or 0) if count_row else 0
    period_has_matches: bool | None = None
    if total_rows == 0 and has_date_filter:
        period_has_matches = _check_period_has_matches()
    if total_rows == 0 or not is_filtered:
        source_msg_count, source_earliest_ts, source_latest_ts = _load_source_stats()
    else:
        source_msg_count, source_earliest_ts, source_latest_ts = 0, 0, 0
    if total_rows == 0:
        return (
            chats,
            list(contacts.values()),
            lid_mappings,
            CountedIterable(
                iter(()),
                total=0,
                source_message_count=source_msg_count,
                source_earliest_ts=source_earliest_ts,
                source_latest_ts=source_latest_ts,
                period_has_matches=period_has_matches,
            ),
            [],
        )

    media_join = ""
    media_sel = "'' AS fpath, '' AS mime, 0 AS fsize, 0 AS mdur, '' AS mcap"
    if include_media and has_media and "message_row_id" in media_cols:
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
    if not for_preview and has_loc and "message_row_id" in loc_cols:
        loc_join = "LEFT JOIN message_location ml ON m._id = ml.message_row_id"
        la = "ml.latitude" if "latitude" in loc_cols else "NULL"
        ln = "ml.longitude" if "longitude" in loc_cols else "NULL"
        pn = "COALESCE(ml.place_name, '')" if "place_name" in loc_cols else "''"
        loc_sel = f"{la} AS lat, {ln} AS lng, {pn} AS loc_name"

    vc_join = ""
    vc_sel = "'' AS vcard_txt"
    if not for_preview and has_vcard and "message_row_id" in vcard_cols:
        vc_join = "LEFT JOIN message_vcard mv ON m._id = mv.message_row_id"
        vt = "COALESCE(mv.vcard, '')" if "vcard" in vcard_cols else "''"
        vc_sel = f"{vt} AS vcard_txt"

    q_join = ""
    q_sel = "'' AS q_id, '' AS q_text"
    if not for_preview and has_quoted and "message_row_id" in quoted_cols:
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
    order_sql = "ORDER BY m.timestamp ASC, m._id ASC" if "timestamp" in msg_cols else "ORDER BY m._id ASC"

    cur = conn.execute(
        f"""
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
        {where_sql}
        {order_sql}
        """,
        params,
    )

    chat_name_map = {c.jid: c.name for c in chats}

    def _iter() -> Iterable[ImportedMessage]:
        try:
            while True:
                if cancel_check is not None and cancel_check():
                    raise LocalImportError("cancelled")
                batch = cur.fetchmany(2000)
                if not batch:
                    break
                for row in batch:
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
                    ts = _android_ts(row["ts"])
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
                        media=(
                            _build_media_ref(
                                raw_type,
                                fpath,
                                mime,
                                int(row["fsize"] or 0),
                                dur_sec,
                                is_ptt,
                                media_dir,
                                resolve_loader=(
                                    bool(_ANDROID_TYPES[raw_type][1])
                                    and (
                                        allowed_media_kinds is None
                                        or _ANDROID_TYPES[raw_type][1] in allowed_media_kinds
                                    )
                                    and media_matches_direction(from_me, media_direction)
                                ),
                            )
                            if include_media
                            else None
                        ),
                    )
                time.sleep(0)
        finally:
            cur.close()

    return (
        chats,
        list(contacts.values()),
        lid_mappings,
        CountedIterable(
            _iter(),
            total=total_rows,
            on_close=cur.close,
            source_message_count=source_msg_count,
            source_earliest_ts=source_earliest_ts,
            source_latest_ts=source_latest_ts,
            period_has_matches=period_has_matches,
        ),
        [],
    )


def _read_legacy_android(
    conn: sqlite3.Connection,
    media_dir: str,
    *,
    include_media: bool = True,
    allowed_media_kinds: frozenset[str] | None = None,
    media_direction: str = MEDIA_DIRECTION_ALL,
    chat_scope: str = CHAT_SCOPE_ALL,
    selected_chat_jids=(),
    date_from_ts: int = 0,
    date_to_ts: int = 0,
    existing_chats: set[str] | None = None,
    lid_to_phone: dict[str, str] | None = None,
    for_preview: bool = False,
    cancel_check: Callable[[], bool] | None = None,
):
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

    type_clause = (
        "media_wa_type IN (0, 1, 2, 3, 4, 5, 9, 13, 16, 20)"
        if "media_wa_type" in cols
        else ""
    )

    def _load_source_stats() -> tuple[int, int, int]:
        agg_where = f"WHERE {type_clause}" if type_clause else ""
        if "timestamp" in cols:
            agg_sql = (
                "SELECT COUNT(*), "
                "MIN(CASE WHEN timestamp > 0 THEN timestamp END), "
                "MAX(CASE WHEN timestamp > 0 THEN timestamp END) "
                f"FROM messages {agg_where}"
            )
        else:
            agg_sql = f"SELECT COUNT(*), NULL, NULL FROM messages {agg_where}"
        agg_row = conn.execute(agg_sql).fetchone()
        return (
            int(agg_row[0] or 0) if agg_row else 0,
            _android_ts(agg_row[1]) if agg_row else 0,
            _android_ts(agg_row[2]) if agg_row else 0,
        )

    date_clauses, date_params = _android_date_sql_clauses(
        cols, "timestamp", date_from_ts, date_to_ts
    )
    has_date_filter = bool(date_from_ts > 0 or date_to_ts > 0)
    has_scope_filter = bool(chat_scope and chat_scope != CHAT_SCOPE_ALL)
    is_filtered = has_scope_filter or has_date_filter

    base_clauses: list[str] = []
    base_params: list = []
    if type_clause:
        base_clauses.append(type_clause)
    base_clauses.extend(date_clauses)
    base_params.extend(date_params)

    def _check_period_has_matches() -> bool | None:
        if not has_date_filter:
            return None
        p_where = f"WHERE {' AND '.join(base_clauses)}" if base_clauses else ""
        hit = conn.execute(f"SELECT 1 FROM messages {p_where} LIMIT 1", base_params).fetchone()
        return hit is not None

    where_clauses = list(base_clauses)
    params = list(base_params)
    if has_scope_filter and "key_remote_jid" in cols:
        known_chats = set(existing_chats or ())
        lids = dict(lid_to_phone or {})
        expanded_selected = (
            expand_selected_chat_jids(selected_chat_jids, known_chats, lids)
            if chat_scope == CHAT_SCOPE_SELECTED
            else frozenset()
        )
        raw_jids = [
            str(r[0]) for r in conn.execute("SELECT DISTINCT key_remote_jid FROM messages").fetchall() if r[0]
        ]
        matching_raw: list[str] = []
        for raw_jid in raw_jids:
            norm = normalize_jid(raw_jid)
            if not norm:
                continue
            resolved = resolve_chat_jid(norm, known_chats, lids)
            if chat_matches_scope(
                resolved,
                resolved.endswith("@g.us"),
                chat_scope,
                expanded_selected,
                SOURCE_ANDROID_BACKUP,
            ):
                matching_raw.append(raw_jid)
        if not matching_raw:
            contacts = [
                ImportedContact(jid=c.jid, name=c.name)
                for c in chats_map.values() if not c.is_group and c.name
            ]
            source_msg_count, source_earliest_ts, source_latest_ts = _load_source_stats()
            return (
                list(chats_map.values()),
                contacts,
                {},
                CountedIterable(
                    iter(()),
                    total=0,
                    source_message_count=source_msg_count,
                    source_earliest_ts=source_earliest_ts,
                    source_latest_ts=source_latest_ts,
                    period_has_matches=_check_period_has_matches(),
                ),
                [],
            )
        marks = ",".join("?" for _ in matching_raw)
        where_clauses.append(f"key_remote_jid IN ({marks})")
        params.extend(matching_raw)

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    count_row = conn.execute(f"SELECT COUNT(*) FROM messages {where_sql}", params).fetchone()
    total_rows = int(count_row[0] or 0) if count_row else 0
    period_has_matches: bool | None = None
    if total_rows == 0 and has_date_filter:
        period_has_matches = _check_period_has_matches()
    if total_rows == 0 or not is_filtered:
        source_msg_count, source_earliest_ts, source_latest_ts = _load_source_stats()
    else:
        source_msg_count, source_earliest_ts, source_latest_ts = 0, 0, 0

    if total_rows == 0:
        contacts = [
            ImportedContact(jid=c.jid, name=c.name)
            for c in chats_map.values() if not c.is_group and c.name
        ]
        return (
            list(chats_map.values()),
            contacts,
            {},
            CountedIterable(
                iter(()),
                total=0,
                source_message_count=source_msg_count,
                source_earliest_ts=source_earliest_ts,
                source_latest_ts=source_latest_ts,
                period_has_matches=period_has_matches,
            ),
            [],
        )

    m_name = "COALESCE(media_name, '')" if "media_name" in cols else "''"
    m_mime = "COALESCE(media_mime_type, '')" if "media_mime_type" in cols else "''"
    m_cap = "COALESCE(media_caption, '')" if "media_caption" in cols else "''"
    m_size = "COALESCE(media_size, 0)" if "media_size" in cols else "0"
    m_dur = "COALESCE(media_duration, 0)" if "media_duration" in cols else "0"
    rem_res = "COALESCE(remote_resource, '')" if "remote_resource" in cols else "''"
    order_sql = "ORDER BY timestamp ASC, _id ASC" if "timestamp" in cols else "ORDER BY _id ASC"

    cur = conn.execute(
        f"""
        SELECT _id, key_remote_jid, key_from_me, key_id, data, timestamp,
               COALESCE(media_wa_type, 0) AS mtype,
               {m_mime} AS mime, {m_cap} AS cap, {m_name} AS fname,
               {m_size} AS fsize, {m_dur} AS dur, {rem_res} AS rr
        FROM messages
        {where_sql}
        {order_sql}
        """,
        params,
    )

    def _iter() -> Iterable[ImportedMessage]:
        try:
            while True:
                if cancel_check is not None and cancel_check():
                    raise LocalImportError("cancelled")
                batch = cur.fetchmany(2000)
                if not batch:
                    break
                for row in batch:
                    jid = normalize_jid(str(row["key_remote_jid"] or ""))
                    if not jid:
                        continue
                    if jid not in chats_map:
                        chats_map[jid] = ImportedChat(jid=jid, is_group=jid.endswith("@g.us"))
                    raw_type = int(row["mtype"] or 0)
                    if raw_type not in _ANDROID_TYPES:
                        continue
                    from_me = bool(row["key_from_me"])
                    ts = _android_ts(row["timestamp"])
                    data_text = str(row["data"] or "")
                    cap = str(row["cap"] or "")
                    msg_id = str(row["key_id"] or "").strip() or deterministic_message_id(
                        jid, ts, from_me, "", f"{raw_type}:{data_text[:80]}", seq=int(row["_id"]),
                    )
                    sender_jid = normalize_jid(str(row["rr"] or "")) if (jid.endswith("@g.us") and not from_me) else ""
                    if not jid.endswith("@g.us") and not from_me:
                        sender_jid = jid

                    yield ImportedMessage(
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
                        media=(
                            _build_media_ref(
                                raw_type,
                                str(row["fname"] or ""),
                                str(row["mime"] or ""),
                                int(row["fsize"] or 0),
                                int(row["dur"] or 0),
                                is_ptt=(raw_type == 2),
                                media_dir=media_dir,
                                resolve_loader=(
                                    bool(_ANDROID_TYPES[raw_type][1])
                                    and (
                                        allowed_media_kinds is None
                                        or _ANDROID_TYPES[raw_type][1] in allowed_media_kinds
                                    )
                                    and media_matches_direction(from_me, media_direction)
                                ),
                            )
                            if include_media
                            else None
                        ),
                    )
                time.sleep(0)
        finally:
            cur.close()

    contacts = [
        ImportedContact(jid=c.jid, name=c.name)
        for c in chats_map.values() if not c.is_group and c.name
    ]
    return (
        list(chats_map.values()),
        contacts,
        {},
        CountedIterable(
            _iter(),
            total=total_rows,
            on_close=cur.close,
            source_message_count=source_msg_count,
            source_earliest_ts=source_earliest_ts,
            source_latest_ts=source_latest_ts,
            period_has_matches=period_has_matches,
        ),
        [],
    )


def open_android_source(
    source_path: str,
    hex_key: str = "",
    media_dir: str = "",
    *,
    include_media: bool = True,
    allowed_media_kinds: frozenset[str] | None = None,
    media_direction: str = MEDIA_DIRECTION_ALL,
    chat_scope: str = CHAT_SCOPE_ALL,
    selected_chat_jids=(),
    date_from_ts: int = 0,
    date_to_ts: int = 0,
    existing_chats: set[str] | None = None,
    lid_to_phone: dict[str, str] | None = None,
    for_preview: bool = False,
    cancel_check: Callable[[], bool] | None = None,
):
    """Open an Android ``msgstore.db`` or ``.crypt15`` backup."""
    if not source_path or not os.path.isfile(source_path):
        raise LocalImportError("source_not_found")

    resolved_media_dir = _resolve_android_media_dir(source_path, media_dir)
    tempdir: tempfile.TemporaryDirectory | None = None
    db_path = source_path

    if source_path.lower().endswith(".crypt15") or not _is_sqlite_file(source_path):
        if not hex_key or not hex_key.strip():
            raise LocalImportError("key_required")
        tempdir = decrypted_temp_dir(ANDROID_DB_PREFIX)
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

    filter_kwargs = dict(
        include_media=include_media,
        allowed_media_kinds=allowed_media_kinds,
        media_direction=media_direction,
        chat_scope=chat_scope,
        selected_chat_jids=selected_chat_jids,
        date_from_ts=date_from_ts,
        date_to_ts=date_to_ts,
        existing_chats=existing_chats,
        lid_to_phone=lid_to_phone,
        for_preview=for_preview,
        cancel_check=cancel_check,
    )
    try:
        if _table_exists(conn, "message") and _table_exists(conn, "chat") and _table_exists(conn, "jid"):
            chats, contacts, lids, msgs_iter, warnings = _read_modern_android(
                conn, resolved_media_dir, **filter_kwargs
            )
        elif _table_exists(conn, "messages"):
            chats, contacts, lids, msgs_iter, warnings = _read_legacy_android(
                conn, resolved_media_dir, **filter_kwargs
            )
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

    return (
        chats,
        contacts,
        lids,
        CountedIterable(
            msgs_iter,
            total=len(msgs_iter),
            on_close=_cleanup,
            source_message_count=getattr(msgs_iter, "source_message_count", 0),
            source_earliest_ts=getattr(msgs_iter, "source_earliest_ts", 0),
            source_latest_ts=getattr(msgs_iter, "source_latest_ts", 0),
            period_has_matches=getattr(msgs_iter, "period_has_matches", None),
        ),
        warnings,
    )


def summarize_android_chats(
    source_path: str,
    hex_key: str = "",
    *,
    cancel_check: Callable[[], bool] | None = None,
    progress_cb: Callable[[int], None] | None = None,
) -> tuple[list[tuple[ImportedChat, int, int]], list[ImportedContact], dict[str, str]]:
    """Fast SQLite GROUP BY summary of chats in an Android ``msgstore.db`` or ``.crypt15``."""
    if cancel_check is not None and cancel_check():
        raise LocalImportError("cancelled")
    if progress_cb is not None:
        progress_cb(5)
    if not source_path or not os.path.isfile(source_path):
        raise LocalImportError("source_not_found")

    db_path = source_path

    if source_path.lower().endswith(".crypt15") or not _is_sqlite_file(source_path):
        db_path = _get_or_decrypt_android_db(source_path, hex_key)
    if cancel_check is not None and cancel_check():
        raise LocalImportError("cancelled")
    if progress_cb is not None:
        progress_cb(40)

    try:
        conn = _open_sqlite_readonly(db_path)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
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
                    "GROUP BY +chat_row_id"
                )
            else:
                agg_sql = (
                    f"SELECT chat_row_id, COUNT(*), {ts_expr} "
                    "FROM message "
                    "GROUP BY +chat_row_id"
                )
            if cancel_check is not None and cancel_check():
                raise LocalImportError("cancelled")
            if progress_cb is not None:
                progress_cb(70)
            chat_stats: list[tuple[ImportedChat, int, int]] = []
            acur = conn.execute(agg_sql)
            try:
                for cid, count, max_ts in acur:
                    if cancel_check is not None and cancel_check():
                        raise LocalImportError("cancelled")
                    if cid is None or not count:
                        continue
                    chat = chat_by_id.get(int(cid))
                    if chat is None:
                        continue
                    ts_raw = int(max_ts or 0)
                    ts = ts_raw // 1000 if ts_raw > 1_000_000_000_000 else max(0, ts_raw)
                    chat_stats.append((chat, int(count), ts))
            finally:
                acur.close()
            if progress_cb is not None:
                progress_cb(95)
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


def summarize_android_preview(
    source_path: str,
    hex_key: str = "",
    media_dir: str = "",
    *,
    allowed_media_kinds: frozenset[str] = frozenset(),
    media_direction: str = MEDIA_DIRECTION_ALL,
    chat_scope: str = CHAT_SCOPE_ALL,
    selected_chat_jids=(),
    date_from_ts: int = 0,
    date_to_ts: int = 0,
    existing_chats: set[str] | None = None,
    lid_to_phone: dict[str, str] | None = None,
    filters_active: bool = False,
    cancel_check: Callable[[], bool] | None = None,
    progress_cb: Callable[[int], None] | None = None,
):
    """Fast SQLite GROUP BY preview summary for Android ``msgstore.db`` / ``.crypt15``."""
    if cancel_check is not None and cancel_check():
        raise LocalImportError("cancelled")
    if progress_cb is not None:
        progress_cb(5)
    if not source_path or not os.path.isfile(source_path):
        raise LocalImportError("source_not_found")

    resolved_media_dir = _resolve_android_media_dir(source_path, media_dir)
    db_path = source_path

    if source_path.lower().endswith(".crypt15") or not _is_sqlite_file(source_path):
        db_path = _get_or_decrypt_android_db(source_path, hex_key)
    if progress_cb is not None:
        progress_cb(35)

    try:
        conn = _open_sqlite_readonly(db_path)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        raise LocalImportError("corrupt_source") from exc

    try:
        has_date_filter = bool(date_from_ts > 0 or date_to_ts > 0)
        has_scope_filter = bool(chat_scope and chat_scope != CHAT_SCOPE_ALL)
        mapped_types = sorted({
            t for kind in allowed_media_kinds for t in _MEDIA_KIND_TO_ANDROID_TYPES.get(kind, ())
        })

        if _table_exists(conn, "message") and _table_exists(conn, "chat") and _table_exists(conn, "jid"):
            msg_cols = _table_columns(conn, "message")
            jid_cols = _table_columns(conn, "jid")
            if "chat_row_id" not in msg_cols:
                return None

            lid_mappings: dict[str, str] = {}
            if _table_exists(conn, "jid_map"):
                jm_cols = _table_columns(conn, "jid_map")
                if {"lid_row_id", "jid_row_id"}.issubset(jm_cols):
                    jcur = conn.execute(
                        "SELECT lj.raw_string, pj.raw_string FROM jid_map jm "
                        "JOIN jid lj ON jm.lid_row_id = lj._id "
                        "JOIN jid pj ON jm.jid_row_id = pj._id"
                    )
                    try:
                        for l_raw, p_raw in jcur.fetchall():
                            lid = normalize_jid(l_raw or "")
                            phone = normalize_jid(p_raw or "")
                            if lid.endswith("@lid") and phone.endswith("@s.whatsapp.net"):
                                lid_mappings[lid] = phone
                    finally:
                        jcur.close()

            known_chats = set(existing_chats or ())
            merged_lids = dict(lid_to_phone or {})
            merged_lids.update(lid_mappings)
            expanded_selected = (
                expand_selected_chat_jids(selected_chat_jids, known_chats, merged_lids)
                if chat_scope == CHAT_SCOPE_SELECTED
                else frozenset()
            )

            chat_by_id: dict[int, tuple[str, bool]] = {}
            all_session_jids: set[str] = set()
            raw_sel = "j.raw_string" if "raw_string" in jid_cols else "''"
            ccur = conn.execute(
                f"SELECT c._id AS cid, {raw_sel} AS raw_jid "
                "FROM chat c LEFT JOIN jid j ON c.jid_row_id = j._id"
            )
            try:
                for row in ccur.fetchall():
                    jid = normalize_jid(str(row["raw_jid"] or ""))
                    if not jid:
                        continue
                    resolved = resolve_chat_jid(jid, known_chats, merged_lids)
                    if not resolved:
                        continue
                    is_grp = bool(jid.endswith("@g.us") or resolved.endswith("@g.us"))
                    chat_by_id[int(row["cid"])] = (resolved, is_grp)
                    all_session_jids.add(resolved)
            finally:
                ccur.close()

            type_clause = (
                "message_type IN (0, 1, 2, 3, 4, 5, 9, 13, 16, 20)"
                if "message_type" in msg_cols
                else ""
            )

            def _load_modern_source_stats() -> tuple[int, int, int]:
                agg_where = f"WHERE {type_clause}" if type_clause else ""
                if "timestamp" in msg_cols:
                    agg_sql = (
                        "SELECT COUNT(*), "
                        "MIN(CASE WHEN timestamp > 0 THEN timestamp END), "
                        "MAX(CASE WHEN timestamp > 0 THEN timestamp END) "
                        f"FROM message {agg_where}"
                    )
                else:
                    agg_sql = f"SELECT COUNT(*), NULL, NULL FROM message {agg_where}"
                agg_row = conn.execute(agg_sql).fetchone()
                return (
                    int(agg_row[0] or 0) if agg_row else 0,
                    _android_ts(agg_row[1]) if agg_row else 0,
                    _android_ts(agg_row[2]) if agg_row else 0,
                )

            date_clauses, date_params = _android_date_sql_clauses(
                msg_cols, "m.timestamp", date_from_ts, date_to_ts
            )
            base_clauses: list[str] = []
            base_params: list = []
            if "message_type" in msg_cols:
                base_clauses.append("m.message_type IN (0, 1, 2, 3, 4, 5, 9, 13, 16, 20)")
            base_clauses.extend(date_clauses)
            base_params.extend(date_params)

            def _check_modern_period() -> int:
                if not has_date_filter:
                    return 0
                p_where = f"WHERE {' AND '.join(base_clauses)}" if base_clauses else ""
                hit = conn.execute(f"SELECT 1 FROM message m {p_where} LIMIT 1", base_params).fetchone()
                return 1 if hit is not None else 0

            where_clauses = list(base_clauses)
            params = list(base_params)
            if has_scope_filter:
                matching_ids = [
                    int(cid)
                    for cid, (res_jid, is_grp) in chat_by_id.items()
                    if chat_matches_scope(res_jid, is_grp, chat_scope, expanded_selected, SOURCE_ANDROID_BACKUP)
                ]
                if not matching_ids:
                    sc, smin, smax = _load_modern_source_stats()
                    return (0, 0, 0, 0, 0, 0, sc, smin, smax, _check_modern_period(), [])
                id_lits = ",".join(str(int(cid)) for cid in matching_ids)
                where_clauses.append(f"m.chat_row_id IN ({id_lits})")

            where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
            min_max_sql = (
                "MIN(CASE WHEN m.timestamp > 0 THEN m.timestamp END), "
                "MAX(CASE WHEN m.timestamp > 0 THEN m.timestamp END)"
                if "timestamp" in msg_cols
                else "NULL, NULL"
            )
            matched_chats: set[str] = set()
            msg_count = 0
            earliest = 0
            latest = 0
            group_col = "m.chat_row_id" if has_scope_filter else "+m.chat_row_id"
            gcur = conn.execute(
                f"SELECT m.chat_row_id, COUNT(*), {min_max_sql} "
                f"FROM message m {where_sql} GROUP BY {group_col}",
                params,
            )
            try:
                for cid, cnt, min_t, max_t in gcur.fetchall():
                    if cancel_check is not None and cancel_check():
                        raise LocalImportError("cancelled")
                    if cid is None or not cnt:
                        continue
                    ent = chat_by_id.get(int(cid))
                    if ent is None:
                        continue
                    res_jid, is_grp = ent
                    if not chat_matches_scope(res_jid, is_grp, chat_scope, expanded_selected, SOURCE_ANDROID_BACKUP):
                        continue
                    matched_chats.add(res_jid)
                    msg_count += int(cnt)
                    t_min = _android_ts(min_t)
                    t_max = _android_ts(max_t)
                    if t_min > 0:
                        earliest = t_min if earliest == 0 else min(earliest, t_min)
                    if t_max > 0:
                        latest = max(latest, t_max)
            finally:
                gcur.close()

            if msg_count == 0:
                sc, smin, smax = _load_modern_source_stats()
                if progress_cb is not None:
                    progress_cb(100)
                return (
                    len(all_session_jids) if not filters_active else 0,
                    0, 0, 0, 0, 0, sc, smin, smax, _check_modern_period(), [],
                )

            if progress_cb is not None:
                progress_cb(75)

            media_count = 0
            media_raw_bytes = 0
            has_media = _table_exists(conn, "message_media")
            media_cols = _table_columns(conn, "message_media") if has_media else set()
            if (
                mapped_types
                and resolved_media_dir
                and has_media
                and "message_row_id" in media_cols
                and "file_path" in media_cols
                and "message_type" in msg_cols
            ):
                fs_col = (
                    "COALESCE(mm.file_size, 0)"
                    if "file_size" in media_cols
                    else ("COALESCE(mm.file_length, 0)" if "file_length" in media_cols else "0")
                )
                m_where = list(where_clauses)
                t_lits = ",".join(str(int(t)) for t in mapped_types)
                m_where.append(f"m.message_type IN ({t_lits})")
                if "from_me" in msg_cols:
                    if media_direction == MEDIA_DIRECTION_RECEIVED:
                        m_where.append("COALESCE(m.from_me, 0) = 0")
                    elif media_direction == MEDIA_DIRECTION_SENT:
                        m_where.append("COALESCE(m.from_me, 0) != 0")
                m_where.append("mm.file_path IS NOT NULL AND mm.file_path != ''")
                m_sql = (
                    f"SELECT m.chat_row_id, mm.file_path, {fs_col} "
                    "FROM message m "
                    "JOIN message_media mm ON m._id = mm.message_row_id "
                    f"WHERE {' AND '.join(m_where)}"
                )
                by_path: dict[str, list[int]] = {}
                mcur = conn.execute(m_sql, params)
                try:
                    while True:
                        if cancel_check is not None and cancel_check():
                            raise LocalImportError("cancelled")
                        batch = mcur.fetchmany(4000)
                        if not batch:
                            break
                        for cid, fpath, fsize in batch:
                            if cid is None or int(cid) not in chat_by_id or not fpath:
                                continue
                            key = str(fpath)
                            bucket = by_path.get(key)
                            if bucket is None:
                                bucket = [0, 0, 0]
                                by_path[key] = bucket
                            bucket[0] += 1
                            sz = int(fsize or 0)
                            if sz > 0:
                                bucket[1] += sz
                            else:
                                bucket[2] += 1
                        time.sleep(0)
                finally:
                    mcur.close()

                for fpath, (cnt, known_b, unk_cnt) in by_path.items():
                    if cancel_check is not None and cancel_check():
                        raise LocalImportError("cancelled")
                    disk_p = _resolve_media_file(resolved_media_dir, fpath)
                    if not disk_p:
                        continue
                    media_count += cnt
                    extra_b = 0
                    if unk_cnt > 0:
                        try:
                            extra_b = unk_cnt * os.path.getsize(disk_p)
                        except OSError:
                            extra_b = 0
                    media_raw_bytes += known_b + extra_b

            chat_total = len(all_session_jids | matched_chats) if not filters_active else len(matched_chats)
            is_filtered = has_date_filter or has_scope_filter
            src_cnt, src_min, src_max = (0, 0, 0) if is_filtered else (msg_count, earliest, latest)
            if progress_cb is not None:
                progress_cb(100)
            return (
                chat_total, msg_count, media_count, media_raw_bytes,
                earliest, latest, src_cnt, src_min, src_max, 1, [],
            )

        if _table_exists(conn, "messages"):
            return None

        raise LocalImportError("unsupported_format")
    finally:
        conn.close()
