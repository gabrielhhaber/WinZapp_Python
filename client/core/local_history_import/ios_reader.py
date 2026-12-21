"""Reader for iOS WhatsApp containers (ChatStorage.sqlite + ContactsV2.sqlite + Media).

Works identically for:
* extracted folders (from WQFiles, iMazing, or manual extraction), and
* local Windows backups read directly through ``IosBackupExtractor``.
"""

from __future__ import annotations

import mimetypes
import os
import sqlite3
import time
import urllib.parse
from typing import Callable, Iterable

from core.local_history_import.filters import (
    chat_matches_scope,
    expand_selected_chat_jids,
    media_matches_direction,
)
from core.local_history_import.ios_backup_crypto import (
    IosBackupExtractor,
    IosBackupMediaLookup,
    _normalize_media_rel_keys,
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
    SOURCE_IOS_BACKUP,
    SOURCE_IOS_FOLDER,
)

APPLE_CORE_DATA_EPOCH = 978307200

# iOS ZWAMESSAGE.ZMESSAGETYPE mapping
_IOS_MEDIA_KINDS = {
    1: ("imageMessage", "image"),
    2: ("videoMessage", "video"),
    3: ("audioMessage", "audio"),
    4: ("contactMessage", ""),
    5: ("locationMessage", ""),
    8: ("documentMessage", "document"),
    11: ("videoMessage", "video"),  # GIF
    15: ("stickerMessage", "sticker"),
}

_MEDIA_KIND_TO_IOS_TYPES = {
    "image": (1,),
    "video": (2, 11),
    "audio": (3,),
    "document": (8,),
    "sticker": (15,),
}


def resolve_ios_folder(path: str) -> tuple[str, str, str]:
    """Locate ``ChatStorage.sqlite``, optional ``ContactsV2.sqlite``, and root dir."""
    if not path or not os.path.exists(path):
        raise LocalImportError("source_not_found")

    if os.path.isfile(path):
        base = os.path.basename(path)
        if base == "ChatStorage.sqlite.enc":
            raise LocalImportError("e2ee_excluded")
        if base.lower().endswith(".sqlite"):
            root = os.path.dirname(path)
            contacts = os.path.join(root, "ContactsV2.sqlite")
            return path, contacts if os.path.isfile(contacts) else "", root
        raise LocalImportError("unsupported_format")

    direct = os.path.join(path, "ChatStorage.sqlite")
    if os.path.isfile(direct):
        contacts = os.path.join(path, "ContactsV2.sqlite")
        return direct, contacts if os.path.isfile(contacts) else "", path

    enc_direct = os.path.join(path, "ChatStorage.sqlite.enc")
    if os.path.isfile(enc_direct):
        raise LocalImportError("e2ee_excluded")

    # Bounded shallow search (common container layouts put DB in root or Documents/)
    for sub in ("Documents", "Library/Application Support", "Library"):
        candidate = os.path.join(path, *sub.split("/"), "ChatStorage.sqlite")
        if os.path.isfile(candidate):
            parent = os.path.dirname(candidate)
            contacts = os.path.join(parent, "ContactsV2.sqlite")
            if not os.path.isfile(contacts):
                contacts = os.path.join(path, "ContactsV2.sqlite")
            return candidate, contacts if os.path.isfile(contacts) else "", path
        if os.path.isfile(os.path.join(path, *sub.split("/"), "ChatStorage.sqlite.enc")):
            raise LocalImportError("e2ee_excluded")

    raise LocalImportError("source_not_found")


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


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    return {row[1] for row in rows}


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _apple_ts(raw) -> int:
    if raw is None:
        return 0
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return 0
    if val <= 0:
        return 0
    # Some exports already store Unix seconds; CoreData values after 2001 are < 1.5e9.
    if val > 1_400_000_000:
        return int(val)
    return int(val + APPLE_CORE_DATA_EPOCH)


def _read_ios_contacts_db(contacts_db: str) -> dict[str, str]:
    names: dict[str, str] = {}
    if not contacts_db or not os.path.isfile(contacts_db):
        return names
    try:
        conn = sqlite3.connect(contacts_db)
        if not _table_exists(conn, "ZWAADDRESSBOOKCONTACT"):
            conn.close()
            return names
        cols = _table_columns(conn, "ZWAADDRESSBOOKCONTACT")
        jid_col = "ZWHATSAPPID" if "ZWHATSAPPID" in cols else ""
        name_col = "ZFULLNAME" if "ZFULLNAME" in cols else ("ZGIVENNAME" if "ZGIVENNAME" in cols else "")
        if jid_col and name_col:
            for jid_raw, full_name in conn.execute(
                f'SELECT "{jid_col}", "{name_col}" FROM ZWAADDRESSBOOKCONTACT'
            ):
                jid = normalize_jid(jid_raw or "")
                cleaned = clean_imported_name(str(full_name)) if full_name else ""
                if jid and cleaned and jid not in names:
                    names[jid] = cleaned
        conn.close()
    except sqlite3.Error:
        pass
    return names


_IOS_EXT_MIME_FALLBACK = {
    ".opus": "audio/ogg; codecs=opus",
    ".ogg": "audio/ogg; codecs=opus",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".pdf": "application/pdf",
}

_NON_PTT_AUDIO_EXTS = frozenset({".mp3", ".m4a", ".wav", ".aac", ".flac", ".wma"})
_NON_PTT_AUDIO_MIMES = frozenset({
    "audio/mpeg",
    "audio/mp4",
    "audio/m4a",
    "audio/x-m4a",
    "audio/wav",
    "audio/x-wav",
    "audio/aac",
    "audio/flac",
    "audio/x-flac",
})


def _resolve_ios_media_metadata(
    msg_type: int,
    rel: str,
    title: str,
    vcard_str: str,
) -> tuple[str, str, bool]:
    """Return ``(filename, mimetype, is_ptt)`` from iOS ``ZWAMEDIAITEM`` fields."""
    rel_base = os.path.basename(rel) if rel else ""
    clean_title = (title or "").strip()
    if clean_title:
        if not os.path.splitext(clean_title)[1] and rel_base:
            rel_ext = os.path.splitext(rel_base)[1]
            filename = f"{clean_title}{rel_ext}" if rel_ext else clean_title
        else:
            filename = clean_title
    else:
        filename = rel_base

    raw_vc = (vcard_str or "").strip()
    mimetype = ""
    if (
        msg_type != 4
        and "/" in raw_vc
        and "\n" not in raw_vc
        and "\r" not in raw_vc
        and not raw_vc.upper().startswith("BEGIN:VCARD")
    ):
        mimetype = raw_vc
    if not mimetype:
        ext = (os.path.splitext(rel_base)[1] or os.path.splitext(filename)[1]).lower()
        if ext in _IOS_EXT_MIME_FALLBACK:
            mimetype = _IOS_EXT_MIME_FALLBACK[ext]
        elif filename:
            guessed, _enc = mimetypes.guess_type(filename)
            if guessed:
                mimetype = guessed

    is_ptt = False
    if msg_type == 3:
        ext = (os.path.splitext(rel_base)[1] or os.path.splitext(filename)[1]).lower()
        clean_mime = mimetype.split(";", 1)[0].strip().lower() if mimetype else ""
        is_ptt = (ext not in _NON_PTT_AUDIO_EXTS) and (clean_mime not in _NON_PTT_AUDIO_MIMES)

    return filename, mimetype, is_ptt


def _build_media_ref(
    msg_type: int,
    local_path: str,
    title: str,
    file_size: int,
    duration: int,
    root_dir: str,
    media_loader_map: dict[str, Callable[[], bytes | None]] | None,
    media_size_map: dict[str, Callable[[], int]] | None = None,
    media_lookup: IosBackupMediaLookup | None = None,
    *,
    vcard_str: str = "",
    resolve_loader: bool = True,
) -> ImportedMediaRef | None:
    if msg_type not in (1, 2, 3, 8, 11, 15):
        return None
    _mtype, kind = _IOS_MEDIA_KINDS[msg_type]
    rel = (local_path or "").replace("\\", "/").lstrip("/")
    filename, mimetype, is_ptt = _resolve_ios_media_metadata(
        msg_type, rel, title, vcard_str
    )
    if not rel or not resolve_loader:
        return ImportedMediaRef(
            kind=kind,
            mimetype=mimetype,
            filename=filename,
            file_size=max(0, int(file_size or 0)),
            duration=duration,
            is_ptt=is_ptt,
            is_gif=(msg_type == 11),
            source_path=rel,
        )

    loader: Callable[[], bytes | None] | None = None
    disk_path = ""
    size = max(0, int(file_size or 0))
    if media_lookup is not None:
        loader, est_size = media_lookup.resolve(rel)
        if size <= 0 and est_size > 0:
            size = est_size
    elif media_loader_map is not None:
        for candidate_key in (
            rel,
            f"Media/{rel}" if not rel.startswith("Media/") else rel,
            rel[len("Media/"):] if rel.startswith("Media/") else rel,
        ):
            if candidate_key in media_loader_map:
                loader = media_loader_map[candidate_key]
                if size <= 0 and media_size_map and candidate_key in media_size_map:
                    size = media_size_map[candidate_key]()
                break
    elif root_dir:
        for candidate_root in (root_dir, os.path.join(root_dir, "Media")):
            resolved = safe_subpath(candidate_root, rel)
            if resolved:
                disk_path = resolved
                break
        if not disk_path and rel.startswith("Media/"):
            disk_path = safe_subpath(root_dir, rel)
        if disk_path:
            loader = (lambda p=disk_path: _read_disk_bytes(p))
            if size <= 0:
                try:
                    size = os.path.getsize(disk_path)
                except OSError:
                    size = 0

    return ImportedMediaRef(
        kind=kind,
        mimetype=mimetype,
        filename=filename,
        file_size=size,
        duration=duration,
        is_ptt=is_ptt,
        is_gif=(msg_type == 11),
        source_path=disk_path or rel,
        loader=loader,
    )


def _resolve_ios_folder_media_path(root_dir: str, rel: str) -> str:
    if not root_dir or not rel:
        return ""
    for candidate_root in (root_dir, os.path.join(root_dir, "Media")):
        resolved = safe_subpath(candidate_root, rel)
        if resolved:
            return resolved
    if rel.startswith("Media/"):
        return safe_subpath(root_dir, rel)
    return ""


def _read_disk_bytes(path: str) -> bytes | None:
    try:
        with open(path, "rb") as stream:
            return stream.read()
    except OSError:
        return None


def _ios_date_sql_clauses(
    msg_cols: set[str],
    date_from_ts: int,
    date_to_ts: int,
) -> tuple[list[str], list]:
    """Return SQL clauses on ``m.ZMESSAGEDATE`` matching CoreData and Unix seconds."""
    if "ZMESSAGEDATE" not in msg_cols or (date_from_ts <= 0 and date_to_ts <= 0):
        return [], []
    clauses: list[str] = ["m.ZMESSAGEDATE > 0"]
    params: list[float] = []
    if date_from_ts > 0:
        cd_from = float(date_from_ts - APPLE_CORE_DATA_EPOCH)
        clauses.append(
            "((m.ZMESSAGEDATE <= 1400000000 AND m.ZMESSAGEDATE >= ?) "
            "OR (m.ZMESSAGEDATE > 1400000000 AND m.ZMESSAGEDATE >= ?))"
        )
        params.extend((cd_from, float(date_from_ts)))
    if date_to_ts > 0:
        # Strict `<` against `date_to_ts + 1` matches `int(val) <= date_to_ts`
        # identically for fractional CoreData floats and Unix timestamps alike.
        cd_to = float(date_to_ts - APPLE_CORE_DATA_EPOCH + 1)
        unix_to = float(date_to_ts + 1)
        clauses.append(
            "((m.ZMESSAGEDATE <= 1400000000 AND m.ZMESSAGEDATE < ?) "
            "OR (m.ZMESSAGEDATE > 1400000000 AND m.ZMESSAGEDATE < ?))"
        )
        params.extend((cd_to, unix_to))
    return clauses, params


def read_ios_storage(
    chat_storage_path: str,
    contacts_db_path: str = "",
    root_dir: str = "",
    media_loader_map: dict[str, Callable[[], bytes | None]] | None = None,
    media_size_map: dict[str, Callable[[], int]] | None = None,
    *,
    media_lookup: IosBackupMediaLookup | None = None,
    include_media: bool = True,
    allowed_media_kinds: frozenset[str] | None = None,
    media_direction: str = MEDIA_DIRECTION_ALL,
    chat_scope: str = CHAT_SCOPE_ALL,
    selected_chat_jids=(),
    date_from_ts: int = 0,
    date_to_ts: int = 0,
    existing_chats: set[str] | None = None,
    lid_to_phone: dict[str, str] | None = None,
    source_kind: str = SOURCE_IOS_FOLDER,
    for_preview: bool = False,
    cancel_check: Callable[[], bool] | None = None,
    media_index_factory: Callable[[set[str] | None], IosBackupMediaLookup] | None = None,
) -> tuple[list[ImportedChat], list[ImportedContact], dict[str, str], Iterable[ImportedMessage], list[str]]:
    """Parse ``ChatStorage.sqlite`` with SQLite pushdown and batched streaming."""
    try:
        conn = _open_sqlite_readonly(chat_storage_path)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        raise LocalImportError("corrupt_source") from exc

    warnings: list[str] = []
    conn_handed_off = False
    try:
        if not _table_exists(conn, "ZWAMESSAGE") or not _table_exists(conn, "ZWACHATSESSION"):
            raise LocalImportError("unsupported_format")

        chat_cols = _table_columns(conn, "ZWACHATSESSION")
        msg_cols = _table_columns(conn, "ZWAMESSAGE")
        has_media = _table_exists(conn, "ZWAMEDIAITEM")
        media_cols = _table_columns(conn, "ZWAMEDIAITEM") if has_media else set()
        has_members = _table_exists(conn, "ZWAGROUPMEMBER")
        member_cols = _table_columns(conn, "ZWAGROUPMEMBER") if has_members else set()

        ab_names = {} if for_preview else _read_ios_contacts_db(contacts_db_path)

        push_names: dict[str, str] = {}
        if not for_preview and _table_exists(conn, "ZWAPROFILEPUSHNAME"):
            pcols = _table_columns(conn, "ZWAPROFILEPUSHNAME")
            if "ZJID" in pcols and "ZPUSHNAME" in pcols:
                for row in conn.execute("SELECT ZJID, ZPUSHNAME FROM ZWAPROFILEPUSHNAME"):
                    jid = normalize_jid(row["ZJID"] or "")
                    cleaned = clean_imported_name(str(row["ZPUSHNAME"])) if row["ZPUSHNAME"] else ""
                    if jid and cleaned:
                        push_names[jid] = cleaned

        group_members: dict[int, tuple[str, str]] = {}
        if not for_preview and has_members and {"Z_PK", "ZMEMBERJID"}.issubset(member_cols):
            name_sel = "ZCONTACTNAME" if "ZCONTACTNAME" in member_cols else "''"
            for row in conn.execute(f"SELECT Z_PK, ZMEMBERJID, {name_sel} AS cname FROM ZWAGROUPMEMBER"):
                jid = normalize_jid(row["ZMEMBERJID"] or "")
                if jid:
                    group_members[int(row["Z_PK"])] = (
                        jid,
                        clean_imported_name(str(row["cname"] or "")),
                    )

        chats: list[ImportedChat] = []
        contacts_by_jid: dict[str, ImportedContact] = {}
        chat_by_pk: dict[int, ImportedChat] = {}
        archived_col = "ZARCHIVED" if "ZARCHIVED" in chat_cols else "0"
        partner_col = "ZPARTNERNAME" if "ZPARTNERNAME" in chat_cols else "''"

        for row in conn.execute(
            f"SELECT Z_PK, ZCONTACTJID, {partner_col} AS pname, {archived_col} AS archived "
            "FROM ZWACHATSESSION"
        ):
            jid = normalize_jid(row["ZCONTACTJID"] or "")
            if not jid:
                continue
            is_group = jid.endswith("@g.us")
            partner = clean_imported_name(str(row["pname"] or ""), is_group=is_group)
            ab_name = ab_names.get(jid, "")
            resolved_name = ab_name or partner
            push_name = "" if is_group else push_names.get(jid, "")
            chat = ImportedChat(
                jid=jid,
                name=resolved_name,
                push_name=push_name,
                is_group=is_group,
                archived=bool(row["archived"]),
            )
            chat_by_pk[int(row["Z_PK"])] = chat
            chats.append(chat)
            if not is_group and (resolved_name or push_name):
                contacts_by_jid[jid] = ImportedContact(
                    jid=jid,
                    name=resolved_name,
                    push_name=push_name,
                )

        for jid, full_name in ab_names.items():
            if jid not in contacts_by_jid and not jid.endswith("@g.us"):
                contacts_by_jid[jid] = ImportedContact(
                    jid=jid,
                    name=full_name,
                    push_name=push_names.get(jid, ""),
                )

        # Defer full-backup aggregate until needed (empty selection or unfiltered).
        type_clause = (
            "ZMESSAGETYPE IN (0, 1, 2, 3, 4, 5, 8, 11, 15)"
            if "ZMESSAGETYPE" in msg_cols
            else ""
        )

        def _load_source_stats() -> tuple[int, int, int]:
            agg_where = f"WHERE {type_clause}" if type_clause else ""
            if "ZMESSAGEDATE" in msg_cols:
                agg_sql = (
                    "SELECT COUNT(*), "
                    "MIN(CASE WHEN ZMESSAGEDATE > 0 THEN ZMESSAGEDATE END), "
                    "MAX(CASE WHEN ZMESSAGEDATE > 0 THEN ZMESSAGEDATE END) "
                    f"FROM ZWAMESSAGE {agg_where}"
                )
            else:
                agg_sql = f"SELECT COUNT(*), NULL, NULL FROM ZWAMESSAGE {agg_where}"
            agg_row = conn.execute(agg_sql).fetchone()
            return (
                int(agg_row[0] or 0) if agg_row else 0,
                _apple_ts(agg_row[1]) if agg_row else 0,
                _apple_ts(agg_row[2]) if agg_row else 0,
            )

        date_clauses, date_params = _ios_date_sql_clauses(msg_cols, date_from_ts, date_to_ts)
        has_date_filter = bool(date_from_ts > 0 or date_to_ts > 0)
        has_scope_filter = bool(chat_scope and chat_scope != CHAT_SCOPE_ALL)
        is_filtered = has_scope_filter or has_date_filter

        base_clauses: list[str] = []
        base_params: list = []
        if "ZMESSAGETYPE" in msg_cols:
            base_clauses.append("m.ZMESSAGETYPE IN (0, 1, 2, 3, 4, 5, 8, 11, 15)")
        base_clauses.extend(date_clauses)
        base_params.extend(date_params)

        def _check_period_has_matches() -> bool | None:
            if not has_date_filter:
                return None
            p_where = f"WHERE {' AND '.join(base_clauses)}" if base_clauses else ""
            hit = conn.execute(f"SELECT 1 FROM ZWAMESSAGE m {p_where} LIMIT 1", base_params).fetchone()
            return hit is not None

        where_clauses = list(base_clauses)
        params = list(base_params)
        if has_scope_filter and "ZCHATSESSION" in msg_cols:
            known_chats = set(existing_chats or ())
            lids = dict(lid_to_phone or {})
            expanded_selected = (
                expand_selected_chat_jids(selected_chat_jids, known_chats, lids)
                if chat_scope == CHAT_SCOPE_SELECTED
                else frozenset()
            )
            matching_pks = [
                int(pk)
                for pk, chat in chat_by_pk.items()
                if chat_matches_scope(
                    resolve_chat_jid(chat.jid, known_chats, lids),
                    bool(chat.is_group or chat.jid.endswith("@g.us")),
                    chat_scope,
                    expanded_selected,
                    source_kind,
                )
            ]
            if not matching_pks:
                period_has = _check_period_has_matches()
                source_msg_count, source_earliest_ts, source_latest_ts = _load_source_stats()
                return (
                    chats,
                    list(contacts_by_jid.values()),
                    {},
                    CountedIterable(
                        iter(()),
                        total=0,
                        source_message_count=source_msg_count,
                        source_earliest_ts=source_earliest_ts,
                        source_latest_ts=source_latest_ts,
                        period_has_matches=period_has,
                    ),
                    warnings,
                )
            pk_literals = ",".join(str(int(pk)) for pk in matching_pks)
            where_clauses.append(f"m.ZCHATSESSION IN ({pk_literals})")

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        count_row = conn.execute(f"SELECT COUNT(*) FROM ZWAMESSAGE m {where_sql}", params).fetchone()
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
                list(contacts_by_jid.values()),
                {},
                CountedIterable(
                    iter(()),
                    total=0,
                    source_message_count=source_msg_count,
                    source_earliest_ts=source_earliest_ts,
                    source_latest_ts=source_latest_ts,
                    period_has_matches=period_has_matches,
                ),
                warnings,
            )

        active_media_lookup = media_lookup
        if include_media and media_index_factory is not None:
            mapped_ios_types: list[int] | None = None
            if allowed_media_kinds is not None:
                mapped_ios_types = sorted({
                    t
                    for kind in allowed_media_kinds
                    for t in _MEDIA_KIND_TO_IOS_TYPES.get(kind, ())
                })
            if mapped_ios_types is not None and not mapped_ios_types:
                active_media_lookup = None
            elif (
                (is_filtered or mapped_ios_types is not None or media_direction != MEDIA_DIRECTION_ALL)
                and has_media
                and "ZMEDIAITEM" in msg_cols
                and "ZMEDIALOCALPATH" in media_cols
            ):
                media_where_parts = list(where_clauses)
                if mapped_ios_types is not None and "ZMESSAGETYPE" in msg_cols:
                    type_literals = ",".join(str(int(t)) for t in mapped_ios_types)
                    media_where_parts.append(f"m.ZMESSAGETYPE IN ({type_literals})")
                if "ZISFROMME" in msg_cols:
                    if media_direction == MEDIA_DIRECTION_RECEIVED:
                        media_where_parts.append("COALESCE(m.ZISFROMME, 0) = 0")
                    elif media_direction == MEDIA_DIRECTION_SENT:
                        media_where_parts.append("COALESCE(m.ZISFROMME, 0) != 0")
                media_where_parts.append("mi.ZMEDIALOCALPATH IS NOT NULL AND mi.ZMEDIALOCALPATH != ''")
                media_sql = (
                    "SELECT DISTINCT mi.ZMEDIALOCALPATH "
                    "FROM ZWAMESSAGE m "
                    "JOIN ZWAMEDIAITEM mi ON m.ZMEDIAITEM = mi.Z_PK "
                    f"WHERE {' AND '.join(media_where_parts)}"
                )
                needed_paths: set[str] = set()
                mcur = conn.execute(media_sql, params)
                try:
                    while True:
                        if cancel_check is not None and cancel_check():
                            raise LocalImportError("cancelled")
                        mbatch = mcur.fetchmany(4000)
                        if not mbatch:
                            break
                        for r in mbatch:
                            if r[0]:
                                needed_paths.add(str(r[0]))
                        time.sleep(0)
                finally:
                    mcur.close()
                active_media_lookup = media_index_factory(needed_paths)
            else:
                active_media_lookup = media_index_factory(None)

        def _select_col(cols: set[str], name: str, alias: str, default_sql: str = "NULL") -> str:
            return f"m.{name} AS {alias}" if name in cols else f"{default_sql} AS {alias}"

        media_join = ""
        media_select = "NULL AS m_path, '' AS m_title, 0 AS m_size, 0 AS m_dur, NULL AS m_lat, NULL AS m_lng, '' AS m_vcard"
        if include_media and has_media and "ZMEDIAITEM" in msg_cols:
            media_join = "LEFT JOIN ZWAMEDIAITEM mi ON m.ZMEDIAITEM = mi.Z_PK"
            m_path = "mi.ZMEDIALOCALPATH" if "ZMEDIALOCALPATH" in media_cols else "NULL"
            m_title = "mi.ZTITLE" if "ZTITLE" in media_cols else "''"
            m_size = "COALESCE(mi.ZFILESIZE, 0)" if "ZFILESIZE" in media_cols else "0"
            m_dur = "COALESCE(mi.ZMOVIEDURATION, 0)" if "ZMOVIEDURATION" in media_cols else "0"
            m_lat = "mi.ZLATITUDE" if "ZLATITUDE" in media_cols else "NULL"
            m_lng = "mi.ZLONGITUDE" if "ZLONGITUDE" in media_cols else "NULL"
            m_vc = "mi.ZVCARDSTRING" if "ZVCARDSTRING" in media_cols else "''"
            media_select = f"{m_path} AS m_path, {m_title} AS m_title, {m_size} AS m_size, {m_dur} AS m_dur, {m_lat} AS m_lat, {m_lng} AS m_lng, {m_vc} AS m_vcard"

        parent_join = ""
        parent_select = "'' AS q_id, '' AS q_text"
        if not for_preview and "ZPARENTMESSAGE" in msg_cols:
            parent_join = "LEFT JOIN ZWAMESSAGE pm ON m.ZPARENTMESSAGE = pm.Z_PK"
            q_id_col = "COALESCE(pm.ZSTANZAID, '')" if "ZSTANZAID" in msg_cols else "''"
            q_text_col = "COALESCE(pm.ZTEXT, '')" if "ZTEXT" in msg_cols else "''"
            parent_select = f"{q_id_col} AS q_id, {q_text_col} AS q_text"

        order_sql = (
            "ORDER BY m.ZMESSAGEDATE ASC, m.Z_PK ASC"
            if "ZMESSAGEDATE" in msg_cols
            else "ORDER BY m.Z_PK ASC"
        )
        query = f"""
            SELECT
                m.Z_PK AS pk,
                m.ZCHATSESSION AS chat_pk,
                {_select_col(msg_cols, 'ZSTANZAID', 'stanza_id', "''")},
                {_select_col(msg_cols, 'ZISFROMME', 'from_me', '0')},
                {_select_col(msg_cols, 'ZMESSAGETYPE', 'msg_type', '0')},
                {_select_col(msg_cols, 'ZTEXT', 'text_body', "''")},
                {_select_col(msg_cols, 'ZMESSAGEDATE', 'msg_date', '0')},
                {_select_col(msg_cols, 'ZFROMJID', 'from_jid', "''")},
                {_select_col(msg_cols, 'ZGROUPMEMBER', 'group_member', 'NULL')},
                {_select_col(msg_cols, 'ZSTARRED', 'starred', '0')},
                {_select_col(msg_cols, 'ZPUSHNAME', 'push_name', "''")},
                {media_select},
                {parent_select}
            FROM ZWAMESSAGE m
            {media_join}
            {parent_join}
            {where_sql}
            {order_sql}
        """

        cur = conn.execute(query, params)
        conn_handed_off = True
    finally:
        if not conn_handed_off:
            conn.close()

    def _close_conn() -> None:
        try:
            cur.close()
        except sqlite3.Error:
            pass
        conn.close()

    def _iter_messages() -> Iterable[ImportedMessage]:
        try:
            while True:
                if cancel_check is not None and cancel_check():
                    raise LocalImportError("cancelled")
                batch = cur.fetchmany(2000)
                if not batch:
                    break
                for row in batch:
                    chat_pk = row["chat_pk"]
                    chat = chat_by_pk.get(int(chat_pk)) if chat_pk is not None else None
                    if chat is None:
                        continue
                    raw_type = int(row["msg_type"] or 0)
                    if raw_type not in (0, 1, 2, 3, 4, 5, 8, 11, 15):
                        continue
                    from_me = bool(row["from_me"])
                    ts = _apple_ts(row["msg_date"])
                    text_body = str(row["text_body"] or "")
                    participant_jid = ""
                    participant_name = ""
                    row_push = clean_imported_name(str(row["push_name"] or ""))
                    if chat.is_group and not from_me:
                        gm_pk = row["group_member"]
                        if gm_pk is not None and int(gm_pk) in group_members:
                            participant_jid, participant_name = group_members[int(gm_pk)]
                        elif row["from_jid"]:
                            participant_jid = normalize_jid(str(row["from_jid"]))
                        if not participant_name and participant_jid:
                            participant_name = clean_imported_name(
                                ab_names.get(participant_jid, "")
                                or push_names.get(participant_jid, "")
                                or row_push
                            )
                    elif not from_me:
                        participant_jid = chat.jid
                        participant_name = chat.name or chat.push_name or row_push

                    msg_id = str(row["stanza_id"] or "").strip()
                    if not msg_id:
                        msg_id = deterministic_message_id(
                            chat.jid, ts, from_me, participant_jid,
                            f"{raw_type}:{text_body[:80]}", seq=int(row["pk"]),
                        )

                    if raw_type == 0:
                        mapped_type = "conversation"
                        text = text_body
                        caption = ""
                    else:
                        mapped_type = _IOS_MEDIA_KINDS[raw_type][0]
                        text = ""
                        caption = text_body

                    media_kind = _IOS_MEDIA_KINDS.get(raw_type, ("", ""))[1]
                    want_loader = (
                        include_media
                        and bool(media_kind)
                        and (allowed_media_kinds is None or media_kind in allowed_media_kinds)
                        and media_matches_direction(from_me, media_direction)
                    )
                    media_ref = (
                        _build_media_ref(
                            raw_type,
                            str(row["m_path"] or ""),
                            str(row["m_title"] or ""),
                            int(row["m_size"] or 0),
                            int(row["m_dur"] or 0),
                            root_dir,
                            media_loader_map,
                            media_size_map=media_size_map,
                            media_lookup=active_media_lookup,
                            vcard_str=str(row["m_vcard"] or ""),
                            resolve_loader=want_loader,
                        )
                        if include_media
                        else None
                    )

                    lat = float(row["m_lat"]) if row["m_lat"] is not None else None
                    lng = float(row["m_lng"]) if row["m_lng"] is not None else None
                    vcard_text = str(row["m_vcard"] or "")
                    vcard_name = str(row["m_title"] or text_body or "")

                    yield ImportedMessage(
                        chat_jid=chat.jid,
                        chat_name=chat.name,
                        is_group=chat.is_group,
                        msg_id=msg_id,
                        from_me=from_me,
                        participant_jid=participant_jid,
                        participant_name=participant_name,
                        timestamp=ts,
                        message_type=mapped_type,
                        text=text,
                        caption=caption,
                        starred=bool(row["starred"]),
                        quoted_id=str(row["q_id"] or ""),
                        quoted_text=str(row["q_text"] or ""),
                        latitude=lat,
                        longitude=lng,
                        location_name=str(row["m_title"] or ""),
                        vcard_name=vcard_name,
                        vcard_text=vcard_text,
                        media=media_ref,
                    )
                time.sleep(0)
        finally:
            cur.close()

    return (
        chats,
        list(contacts_by_jid.values()),
        {},
        CountedIterable(
            _iter_messages(),
            total=total_rows,
            on_close=_close_conn,
            source_message_count=source_msg_count,
            source_earliest_ts=source_earliest_ts,
            source_latest_ts=source_latest_ts,
            period_has_matches=period_has_matches,
        ),
        warnings,
    )


def open_ios_folder_source(
    path: str,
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
    """Open an extracted iOS WhatsApp folder (WQFiles / iMazing / manual)."""
    chat_db, contacts_db, root_dir = resolve_ios_folder(path)
    return read_ios_storage(
        chat_db,
        contacts_db,
        root_dir=root_dir,
        include_media=include_media,
        allowed_media_kinds=allowed_media_kinds,
        media_direction=media_direction,
        chat_scope=chat_scope,
        selected_chat_jids=selected_chat_jids,
        date_from_ts=date_from_ts,
        date_to_ts=date_to_ts,
        existing_chats=existing_chats,
        lid_to_phone=lid_to_phone,
        source_kind=SOURCE_IOS_FOLDER,
        for_preview=for_preview,
        cancel_check=cancel_check,
    )


def open_ios_backup_source(
    backup_dir: str,
    password: str = "",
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
    """Open a Windows iTunes/Apple Devices backup and stream it safely."""
    extractor = IosBackupExtractor(backup_dir, password=password)
    try:
        chat_db, contacts_db, _media_entries = extractor.extract_whatsapp_databases(
            include_media_index=False,
            include_contacts=(not for_preview),
        )
        media_factory = (
            (
                lambda needed: IosBackupMediaLookup(
                    extractor,
                    extractor.load_media_index(
                        needed_rel_paths=needed,
                        cancel_check=cancel_check,
                        include_blobs=(not for_preview),
                    ),
                )
            )
            if include_media
            else None
        )
        chats, contacts, lids, msgs_iter, warnings = read_ios_storage(
            chat_db,
            contacts_db,
            root_dir="",
            include_media=include_media,
            allowed_media_kinds=allowed_media_kinds,
            media_direction=media_direction,
            chat_scope=chat_scope,
            selected_chat_jids=selected_chat_jids,
            date_from_ts=date_from_ts,
            date_to_ts=date_to_ts,
            existing_chats=existing_chats,
            lid_to_phone=lid_to_phone,
            source_kind=SOURCE_IOS_BACKUP,
            for_preview=for_preview,
            cancel_check=cancel_check,
            media_index_factory=media_factory,
        )

        def _close_all() -> None:
            try:
                close_inner = getattr(msgs_iter, "close", None)
                if callable(close_inner):
                    close_inner()
            finally:
                extractor.close()

        return (
            chats,
            contacts,
            lids,
            CountedIterable(
                msgs_iter,
                total=len(msgs_iter),
                on_close=_close_all,
                source_message_count=getattr(msgs_iter, "source_message_count", 0),
                source_earliest_ts=getattr(msgs_iter, "source_earliest_ts", 0),
                source_latest_ts=getattr(msgs_iter, "source_latest_ts", 0),
                period_has_matches=getattr(msgs_iter, "period_has_matches", None),
            ),
            warnings,
        )
    except Exception:
        extractor.close()
        raise


def summarize_ios_storage_chats(
    chat_storage_path: str,
    contacts_db_path: str = "",
    *,
    cancel_check: Callable[[], bool] | None = None,
    progress_cb: Callable[[int], None] | None = None,
) -> tuple[list[tuple[ImportedChat, int, int]], list[ImportedContact], dict[str, str]]:
    """Fast SQLite GROUP BY summary of chats in ``ChatStorage.sqlite`` without loading rows."""
    if cancel_check is not None and cancel_check():
        raise LocalImportError("cancelled")
    if progress_cb is not None:
        progress_cb(50)
    try:
        conn = _open_sqlite_readonly(chat_storage_path)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        raise LocalImportError("corrupt_source") from exc

    try:
        if not _table_exists(conn, "ZWAMESSAGE") or not _table_exists(conn, "ZWACHATSESSION"):
            raise LocalImportError("unsupported_format")

        chat_cols = _table_columns(conn, "ZWACHATSESSION")
        msg_cols = _table_columns(conn, "ZWAMESSAGE")
        if "ZCHATSESSION" not in msg_cols:
            raise LocalImportError("unsupported_format")
        ab_names = _read_ios_contacts_db(contacts_db_path)

        push_names: dict[str, str] = {}
        if _table_exists(conn, "ZWAPROFILEPUSHNAME"):
            pcols = _table_columns(conn, "ZWAPROFILEPUSHNAME")
            if "ZJID" in pcols and "ZPUSHNAME" in pcols:
                pcur = conn.execute("SELECT ZJID, ZPUSHNAME FROM ZWAPROFILEPUSHNAME")
                try:
                    for row in pcur:
                        jid = normalize_jid(row["ZJID"] or "")
                        cleaned = clean_imported_name(str(row["ZPUSHNAME"])) if row["ZPUSHNAME"] else ""
                        if jid and cleaned:
                            push_names[jid] = cleaned
                finally:
                    pcur.close()

        chat_by_pk: dict[int, ImportedChat] = {}
        contacts_by_jid: dict[str, ImportedContact] = {}
        archived_col = "ZARCHIVED" if "ZARCHIVED" in chat_cols else "0"
        partner_col = "ZPARTNERNAME" if "ZPARTNERNAME" in chat_cols else "''"

        ccur = conn.execute(
            f"SELECT Z_PK, ZCONTACTJID, {partner_col} AS pname, {archived_col} AS archived "
            "FROM ZWACHATSESSION"
        )
        try:
            for row in ccur:
                jid = normalize_jid(row["ZCONTACTJID"] or "")
                if not jid:
                    continue
                is_group = jid.endswith("@g.us")
                partner = clean_imported_name(str(row["pname"] or ""), is_group=is_group)
                ab_name = ab_names.get(jid, "")
                resolved_name = ab_name or partner
                push_name = "" if is_group else push_names.get(jid, "")
                chat = ImportedChat(
                    jid=jid,
                    name=resolved_name,
                    push_name=push_name,
                    is_group=is_group,
                    archived=bool(row["archived"]),
                )
                chat_by_pk[int(row["Z_PK"])] = chat
                if not is_group and (resolved_name or push_name):
                    contacts_by_jid[jid] = ImportedContact(
                        jid=jid,
                        name=resolved_name,
                        push_name=push_name,
                    )
        finally:
            ccur.close()

        for jid, full_name in ab_names.items():
            if jid not in contacts_by_jid and not jid.endswith("@g.us"):
                contacts_by_jid[jid] = ImportedContact(
                    jid=jid,
                    name=full_name,
                    push_name=push_names.get(jid, ""),
                )

        if cancel_check is not None and cancel_check():
            raise LocalImportError("cancelled")
        if progress_cb is not None:
            progress_cb(70)

        max_date_expr = "MAX(ZMESSAGEDATE)" if "ZMESSAGEDATE" in msg_cols else "0"
        if "ZMESSAGETYPE" in msg_cols:
            agg_sql = (
                f"SELECT ZCHATSESSION, COUNT(*), {max_date_expr} "
                "FROM ZWAMESSAGE "
                "WHERE ZMESSAGETYPE IN (0, 1, 2, 3, 4, 5, 8, 11, 15) "
                "GROUP BY +ZCHATSESSION"
            )
        else:
            agg_sql = (
                f"SELECT ZCHATSESSION, COUNT(*), {max_date_expr} "
                "FROM ZWAMESSAGE "
                "GROUP BY +ZCHATSESSION"
            )

        chat_stats: list[tuple[ImportedChat, int, int]] = []
        acur = conn.execute(agg_sql)
        try:
            for chat_pk, count, max_date in acur:
                if cancel_check is not None and cancel_check():
                    raise LocalImportError("cancelled")
                if chat_pk is None or not count:
                    continue
                chat = chat_by_pk.get(int(chat_pk))
                if chat is None:
                    continue
                chat_stats.append((chat, int(count), _apple_ts(max_date)))
        finally:
            acur.close()
        if progress_cb is not None:
            progress_cb(95)
    finally:
        conn.close()

    return chat_stats, list(contacts_by_jid.values()), {}


def summarize_ios_folder_chats(
    path: str,
    *,
    cancel_check: Callable[[], bool] | None = None,
    progress_cb: Callable[[int], None] | None = None,
):
    """Fast chat summary for an extracted iOS WhatsApp folder."""
    if progress_cb is not None:
        progress_cb(10)
    chat_db, contacts_db, _root_dir = resolve_ios_folder(path)
    return summarize_ios_storage_chats(
        chat_db, contacts_db, cancel_check=cancel_check, progress_cb=progress_cb
    )


def summarize_ios_backup_chats(
    backup_dir: str,
    password: str = "",
    *,
    cancel_check: Callable[[], bool] | None = None,
    progress_cb: Callable[[int], None] | None = None,
):
    """Fast chat summary for a Windows iTunes/Apple Devices backup without indexing media."""
    if cancel_check is not None and cancel_check():
        raise LocalImportError("cancelled")
    if progress_cb is not None:
        progress_cb(5)
    with IosBackupExtractor(backup_dir, password=password) as extractor:
        extract_cb = (
            (lambda p: progress_cb(5 + int(max(0, min(100, p)) * 0.40)))
            if progress_cb is not None
            else None
        )
        chat_db, contacts_db, _media_entries = extractor.extract_whatsapp_databases(
            include_media_index=False,
            include_contacts=True,
            progress_cb=extract_cb,
        )
        return summarize_ios_storage_chats(
            chat_db, contacts_db, cancel_check=cancel_check, progress_cb=progress_cb
        )


def summarize_ios_storage_preview(
    chat_storage_path: str,
    *,
    root_dir: str = "",
    extractor: IosBackupExtractor | None = None,
    allowed_media_kinds: frozenset[str] = frozenset(),
    media_direction: str = MEDIA_DIRECTION_ALL,
    chat_scope: str = CHAT_SCOPE_ALL,
    selected_chat_jids=(),
    date_from_ts: int = 0,
    date_to_ts: int = 0,
    existing_chats: set[str] | None = None,
    lid_to_phone: dict[str, str] | None = None,
    source_kind: str = SOURCE_IOS_FOLDER,
    filters_active: bool = False,
    cancel_check: Callable[[], bool] | None = None,
    progress_cb: Callable[[int], None] | None = None,
):
    """Fast SQLite GROUP BY preview summary without materializing message rows."""
    if cancel_check is not None and cancel_check():
        raise LocalImportError("cancelled")
    if progress_cb is not None:
        progress_cb(45)
    try:
        conn = _open_sqlite_readonly(chat_storage_path)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        raise LocalImportError("corrupt_source") from exc

    try:
        if not _table_exists(conn, "ZWAMESSAGE") or not _table_exists(conn, "ZWACHATSESSION"):
            raise LocalImportError("unsupported_format")

        msg_cols = _table_columns(conn, "ZWAMESSAGE")
        if "ZCHATSESSION" not in msg_cols:
            return None

        has_media = _table_exists(conn, "ZWAMEDIAITEM")
        media_cols = _table_columns(conn, "ZWAMEDIAITEM") if has_media else set()

        known_chats = set(existing_chats or ())
        lids = dict(lid_to_phone or {})
        expanded_selected = (
            expand_selected_chat_jids(selected_chat_jids, known_chats, lids)
            if chat_scope == CHAT_SCOPE_SELECTED
            else frozenset()
        )

        chat_by_pk: dict[int, tuple[str, bool]] = {}
        all_session_jids: set[str] = set()
        scur = conn.execute("SELECT Z_PK, ZCONTACTJID FROM ZWACHATSESSION")
        try:
            for row in scur.fetchall():
                jid = normalize_jid(row["ZCONTACTJID"] or "")
                if not jid:
                    continue
                resolved = resolve_chat_jid(jid, known_chats, lids)
                if not resolved:
                    continue
                is_group = bool(jid.endswith("@g.us") or resolved.endswith("@g.us"))
                chat_by_pk[int(row["Z_PK"])] = (resolved, is_group)
                all_session_jids.add(resolved)
        finally:
            scur.close()

        type_clause = (
            "ZMESSAGETYPE IN (0, 1, 2, 3, 4, 5, 8, 11, 15)"
            if "ZMESSAGETYPE" in msg_cols
            else ""
        )

        def _load_source_stats() -> tuple[int, int, int]:
            agg_where = f"WHERE {type_clause}" if type_clause else ""
            if "ZMESSAGEDATE" in msg_cols:
                agg_sql = (
                    "SELECT COUNT(*), "
                    "MIN(CASE WHEN ZMESSAGEDATE > 0 THEN ZMESSAGEDATE END), "
                    "MAX(CASE WHEN ZMESSAGEDATE > 0 THEN ZMESSAGEDATE END) "
                    f"FROM ZWAMESSAGE {agg_where}"
                )
            else:
                agg_sql = f"SELECT COUNT(*), NULL, NULL FROM ZWAMESSAGE {agg_where}"
            agg_row = conn.execute(agg_sql).fetchone()
            return (
                int(agg_row[0] or 0) if agg_row else 0,
                _apple_ts(agg_row[1]) if agg_row else 0,
                _apple_ts(agg_row[2]) if agg_row else 0,
            )

        date_clauses, date_params = _ios_date_sql_clauses(msg_cols, date_from_ts, date_to_ts)
        has_date_filter = bool(date_from_ts > 0 or date_to_ts > 0)
        has_scope_filter = bool(chat_scope and chat_scope != CHAT_SCOPE_ALL)
        is_filtered = has_scope_filter or has_date_filter

        base_clauses: list[str] = []
        base_params: list = []
        if "ZMESSAGETYPE" in msg_cols:
            base_clauses.append("m.ZMESSAGETYPE IN (0, 1, 2, 3, 4, 5, 8, 11, 15)")
        base_clauses.extend(date_clauses)
        base_params.extend(date_params)

        def _check_period_matched() -> int:
            if not has_date_filter:
                return 0
            p_where = f"WHERE {' AND '.join(base_clauses)}" if base_clauses else ""
            hit = conn.execute(
                f"SELECT 1 FROM ZWAMESSAGE m {p_where} LIMIT 1", base_params
            ).fetchone()
            return 1 if hit is not None else 0

        where_clauses = list(base_clauses)
        params = list(base_params)
        if has_scope_filter:
            matching_pks = [
                int(pk)
                for pk, (res_jid, is_grp) in chat_by_pk.items()
                if chat_matches_scope(res_jid, is_grp, chat_scope, expanded_selected, source_kind)
            ]
            if not matching_pks:
                src_cnt, src_min, src_max = _load_source_stats()
                return (
                    0, 0, 0, 0, 0, 0,
                    src_cnt, src_min, src_max, _check_period_matched(), [],
                )
            pk_literals = ",".join(str(int(pk)) for pk in matching_pks)
            where_clauses.append(f"m.ZCHATSESSION IN ({pk_literals})")

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        if "ZMESSAGEDATE" in msg_cols:
            min_max_sql = (
                "MIN(CASE WHEN m.ZMESSAGEDATE > 0 THEN m.ZMESSAGEDATE END), "
                "MAX(CASE WHEN m.ZMESSAGEDATE > 0 THEN m.ZMESSAGEDATE END)"
            )
        else:
            min_max_sql = "NULL, NULL"

        matched_chats: set[str] = set()
        msg_count = 0
        earliest = 0
        latest = 0

        group_col = "m.ZCHATSESSION" if has_scope_filter else "+m.ZCHATSESSION"
        gcur = conn.execute(
            f"SELECT m.ZCHATSESSION, COUNT(*), {min_max_sql} "
            f"FROM ZWAMESSAGE m {where_sql} GROUP BY {group_col}",
            params,
        )
        try:
            for chat_pk, cnt, min_dt, max_dt in gcur.fetchall():
                if cancel_check is not None and cancel_check():
                    raise LocalImportError("cancelled")
                if chat_pk is None or not cnt:
                    continue
                entry = chat_by_pk.get(int(chat_pk))
                if entry is None:
                    continue
                res_jid, is_grp = entry
                if not chat_matches_scope(res_jid, is_grp, chat_scope, expanded_selected, source_kind):
                    continue
                matched_chats.add(res_jid)
                msg_count += int(cnt)
                t_min = _apple_ts(min_dt)
                t_max = _apple_ts(max_dt)
                if t_min > 0:
                    earliest = t_min if earliest == 0 else min(earliest, t_min)
                if t_max > 0:
                    latest = max(latest, t_max)
        finally:
            gcur.close()

        if msg_count == 0:
            src_cnt, src_min, src_max = _load_source_stats()
            if progress_cb is not None:
                progress_cb(100)
            return (
                len(all_session_jids) if not filters_active else 0,
                0, 0, 0, 0, 0,
                src_cnt, src_min, src_max, _check_period_matched(), [],
            )

        if progress_cb is not None:
            progress_cb(65)

        if not is_filtered:
            src_cnt, src_min, src_max = msg_count, earliest, latest
        else:
            src_cnt, src_min, src_max = 0, 0, 0

        media_count = 0
        media_raw_bytes = 0
        mapped_types = sorted({
            t for kind in allowed_media_kinds for t in _MEDIA_KIND_TO_IOS_TYPES.get(kind, ())
        })
        if (
            mapped_types
            and has_media
            and "ZMEDIAITEM" in msg_cols
            and "ZMEDIALOCALPATH" in media_cols
            and "ZMESSAGETYPE" in msg_cols
        ):
            m_where = list(where_clauses)
            t_lits = ",".join(str(int(t)) for t in mapped_types)
            m_where.append(f"m.ZMESSAGETYPE IN ({t_lits})")
            if "ZISFROMME" in msg_cols:
                if media_direction == MEDIA_DIRECTION_RECEIVED:
                    m_where.append("COALESCE(m.ZISFROMME, 0) = 0")
                elif media_direction == MEDIA_DIRECTION_SENT:
                    m_where.append("COALESCE(m.ZISFROMME, 0) != 0")
            m_where.append("mi.ZMEDIALOCALPATH IS NOT NULL AND mi.ZMEDIALOCALPATH != ''")
            size_col = "COALESCE(mi.ZFILESIZE, 0)" if "ZFILESIZE" in media_cols else "0"
            m_sql = (
                f"SELECT m.ZCHATSESSION, mi.ZMEDIALOCALPATH, {size_col} "
                "FROM ZWAMESSAGE m "
                "JOIN ZWAMEDIAITEM mi ON m.ZMEDIAITEM = mi.Z_PK "
                f"WHERE {' AND '.join(m_where)}"
            )
            by_rel: dict[str, list[int]] = {}
            mcur = conn.execute(m_sql, params)
            try:
                while True:
                    if cancel_check is not None and cancel_check():
                        raise LocalImportError("cancelled")
                    batch = mcur.fetchmany(4000)
                    if not batch:
                        break
                    for cpk, raw_rel, fsize in batch:
                        if cpk is None or int(cpk) not in chat_by_pk or not raw_rel:
                            continue
                        rel = str(raw_rel).replace("\\", "/").lstrip("/")
                        if not rel:
                            continue
                        bucket = by_rel.get(rel)
                        if bucket is None:
                            bucket = [0, 0, 0]
                            by_rel[rel] = bucket
                        bucket[0] += 1
                        sz = int(fsize or 0)
                        if sz > 0:
                            bucket[1] += sz
                        else:
                            bucket[2] += 1
                    time.sleep(0)
            finally:
                mcur.close()

            media_groups = [
                (rel, vals[0], vals[1], vals[2]) for rel, vals in by_rel.items()
            ]

            if media_groups:
                if progress_cb is not None:
                    progress_cb(75)
                if extractor is not None:
                    distinct_rels = {rel for rel, *_ in media_groups}
                    needed = distinct_rels if (is_filtered or len(distinct_rels) <= 5000) else None
                    idx_cb = (
                        (lambda p: progress_cb(75 + int(max(0, min(100, p)) * 0.20)))
                        if progress_cb is not None
                        else None
                    )
                    entries = extractor.load_media_index(
                        needed_rel_paths=needed,
                        cancel_check=cancel_check,
                        include_blobs=False,
                        progress_cb=idx_cb,
                    )
                    for rel, cnt, known_b, unk_cnt in media_groups:
                        fid = ""
                        for ckey in _normalize_media_rel_keys(rel):
                            ent = entries.get(ckey)
                            if ent is not None:
                                fid = ent[0]
                                break
                        if not fid:
                            continue
                        media_count += cnt
                        extra_b = (
                            unk_cnt * extractor.file_size_estimate(fid)
                            if unk_cnt > 0
                            else 0
                        )
                        media_raw_bytes += known_b + extra_b
                elif root_dir:
                    for rel, cnt, known_b, unk_cnt in media_groups:
                        disk_p = _resolve_ios_folder_media_path(root_dir, rel)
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
        if progress_cb is not None:
            progress_cb(100)
        return (
            chat_total,
            msg_count,
            media_count,
            media_raw_bytes,
            earliest,
            latest,
            src_cnt,
            src_min,
            src_max,
            1 if msg_count > 0 else 0,
            [],
        )
    finally:
        conn.close()


def summarize_ios_folder_preview(path: str, **kwargs):
    progress_cb = kwargs.get("progress_cb")
    if progress_cb is not None:
        progress_cb(10)
    chat_db, _contacts_db, root_dir = resolve_ios_folder(path)
    return summarize_ios_storage_preview(
        chat_db, root_dir=root_dir, source_kind=SOURCE_IOS_FOLDER, **kwargs
    )


def summarize_ios_backup_preview(backup_dir: str, password: str = "", **kwargs):
    progress_cb = kwargs.get("progress_cb")
    if progress_cb is not None:
        progress_cb(5)
    with IosBackupExtractor(backup_dir, password=password) as extractor:
        extract_cb = (
            (lambda p: progress_cb(5 + int(max(0, min(100, p)) * 0.40)))
            if progress_cb is not None
            else None
        )
        chat_db, _contacts_db, _m = extractor.extract_whatsapp_databases(
            include_media_index=False,
            include_contacts=False,
            progress_cb=extract_cb,
        )
        return summarize_ios_storage_preview(
            chat_db,
            extractor=extractor,
            source_kind=SOURCE_IOS_BACKUP,
            **kwargs,
        )
