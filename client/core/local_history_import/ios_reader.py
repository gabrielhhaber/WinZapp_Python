"""Reader for iOS WhatsApp containers (ChatStorage.sqlite + ContactsV2.sqlite + Media).

Works identically for:
* extracted folders (from WQFiles, iMazing, or manual extraction), and
* local Windows backups read directly through ``IosBackupExtractor``.
"""

from __future__ import annotations

import os
import sqlite3
import urllib.parse
from typing import Callable, Iterable

from core.local_history_import.ios_backup_crypto import IosBackupExtractor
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
    for params in ("mode=ro", "mode=ro&immutable=1"):
        try:
            return sqlite3.connect(f"file:{encoded}?{params}", uri=True)
        except sqlite3.Error:
            continue
    return sqlite3.connect(path)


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


def _build_media_ref(
    msg_type: int,
    local_path: str,
    title: str,
    file_size: int,
    duration: int,
    root_dir: str,
    media_loader_map: dict[str, Callable[[], bytes | None]] | None,
    media_size_map: dict[str, Callable[[], int]] | None = None,
) -> ImportedMediaRef | None:
    if msg_type not in (1, 2, 3, 8, 11, 15):
        return None
    _mtype, kind = _IOS_MEDIA_KINDS[msg_type]
    rel = (local_path or "").replace("\\", "/").lstrip("/")
    if not rel:
        return ImportedMediaRef(
            kind=kind,
            filename=title or "",
            file_size=file_size,
            duration=duration,
            is_ptt=(msg_type == 3),
            is_gif=(msg_type == 11),
        )

    loader: Callable[[], bytes | None] | None = None
    disk_path = ""
    size = max(0, int(file_size or 0))
    if media_loader_map is not None:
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
        filename=title or os.path.basename(rel),
        file_size=size,
        duration=duration,
        is_ptt=(msg_type == 3),
        is_gif=(msg_type == 11),
        source_path=disk_path or rel,
        loader=loader,
    )


def _read_disk_bytes(path: str) -> bytes | None:
    try:
        with open(path, "rb") as stream:
            return stream.read()
    except OSError:
        return None


def read_ios_storage(
    chat_storage_path: str,
    contacts_db_path: str = "",
    root_dir: str = "",
    media_loader_map: dict[str, Callable[[], bytes | None]] | None = None,
    media_size_map: dict[str, Callable[[], int]] | None = None,
) -> tuple[list[ImportedChat], list[ImportedContact], dict[str, str], Iterable[ImportedMessage], list[str]]:
    """Parse ``ChatStorage.sqlite`` and return chats, contacts, LIDs, messages, warnings."""
    try:
        conn = sqlite3.connect(chat_storage_path)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        raise LocalImportError("corrupt_source") from exc

    warnings: list[str] = []
    try:
        if not _table_exists(conn, "ZWAMESSAGE") or not _table_exists(conn, "ZWACHATSESSION"):
            raise LocalImportError("unsupported_format")

        chat_cols = _table_columns(conn, "ZWACHATSESSION")
        msg_cols = _table_columns(conn, "ZWAMESSAGE")
        has_media = _table_exists(conn, "ZWAMEDIAITEM")
        media_cols = _table_columns(conn, "ZWAMEDIAITEM") if has_media else set()
        has_members = _table_exists(conn, "ZWAGROUPMEMBER")
        member_cols = _table_columns(conn, "ZWAGROUPMEMBER") if has_members else set()

        ab_names = _read_ios_contacts_db(contacts_db_path)

        push_names: dict[str, str] = {}
        if _table_exists(conn, "ZWAPROFILEPUSHNAME"):
            pcols = _table_columns(conn, "ZWAPROFILEPUSHNAME")
            if "ZJID" in pcols and "ZPUSHNAME" in pcols:
                for row in conn.execute("SELECT ZJID, ZPUSHNAME FROM ZWAPROFILEPUSHNAME"):
                    jid = normalize_jid(row["ZJID"] or "")
                    cleaned = clean_imported_name(str(row["ZPUSHNAME"])) if row["ZPUSHNAME"] else ""
                    if jid and cleaned:
                        push_names[jid] = cleaned

        group_members: dict[int, tuple[str, str]] = {}
        if has_members and {"Z_PK", "ZMEMBERJID"}.issubset(member_cols):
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

        def _select_col(cols: set[str], name: str, alias: str, default_sql: str = "NULL") -> str:
            return f"m.{name} AS {alias}" if name in cols else f"{default_sql} AS {alias}"

        media_join = ""
        media_select = "NULL AS m_path, '' AS m_title, 0 AS m_size, 0 AS m_dur, NULL AS m_lat, NULL AS m_lng, '' AS m_vcard"
        if has_media and "ZMEDIAITEM" in msg_cols:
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
        if "ZPARENTMESSAGE" in msg_cols:
            parent_join = "LEFT JOIN ZWAMESSAGE pm ON m.ZPARENTMESSAGE = pm.Z_PK"
            q_id_col = "COALESCE(pm.ZSTANZAID, '')" if "ZSTANZAID" in msg_cols else "''"
            q_text_col = "COALESCE(pm.ZTEXT, '')" if "ZTEXT" in msg_cols else "''"
            parent_select = f"{q_id_col} AS q_id, {q_text_col} AS q_text"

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
            ORDER BY m.ZMESSAGEDATE ASC, m.Z_PK ASC
        """

        rows = conn.execute(query).fetchall()
    finally:
        conn.close()

    def _iter_messages() -> Iterable[ImportedMessage]:
        for row in rows:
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

            media_ref = _build_media_ref(
                raw_type,
                str(row["m_path"] or ""),
                str(row["m_title"] or ""),
                int(row["m_size"] or 0),
                int(row["m_dur"] or 0),
                root_dir,
                media_loader_map,
                media_size_map=media_size_map,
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

    return chats, list(contacts_by_jid.values()), {}, CountedIterable(_iter_messages(), total=len(rows)), warnings


def open_ios_folder_source(path: str):
    """Open an extracted iOS WhatsApp folder (WQFiles / iMazing / manual)."""
    chat_db, contacts_db, root_dir = resolve_ios_folder(path)
    return read_ios_storage(chat_db, contacts_db, root_dir=root_dir)


def open_ios_backup_source(backup_dir: str, password: str = ""):
    """Open a Windows iTunes/Apple Devices backup and stream it safely."""
    extractor = IosBackupExtractor(backup_dir, password=password)
    try:
        chat_db, contacts_db, media_entries = extractor.extract_whatsapp_databases()
        loader_map: dict[str, Callable[[], bytes | None]] = {
            rel: (lambda fid=fid, blob=blob: extractor.read_file_bytes(fid, blob))
            for rel, (fid, blob) in media_entries.items()
        }
        size_map: dict[str, Callable[[], int]] = {
            rel: (lambda fid=fid: extractor.file_size_estimate(fid))
            for rel, (fid, _blob) in media_entries.items()
        }
        chats, contacts, lids, msgs_iter, warnings = read_ios_storage(
            chat_db,
            contacts_db,
            root_dir="",
            media_loader_map=loader_map,
            media_size_map=size_map,
        )
        return (
            chats,
            contacts,
            lids,
            CountedIterable(msgs_iter, total=len(msgs_iter), on_close=extractor.close),
            warnings,
        )
    except Exception:
        extractor.close()
        raise


def summarize_ios_storage_chats(
    chat_storage_path: str,
    contacts_db_path: str = "",
) -> tuple[list[tuple[ImportedChat, int, int]], list[ImportedContact], dict[str, str]]:
    """Fast SQLite GROUP BY summary of chats in ``ChatStorage.sqlite`` without loading rows."""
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
                for row in conn.execute("SELECT ZJID, ZPUSHNAME FROM ZWAPROFILEPUSHNAME"):
                    jid = normalize_jid(row["ZJID"] or "")
                    cleaned = clean_imported_name(str(row["ZPUSHNAME"])) if row["ZPUSHNAME"] else ""
                    if jid and cleaned:
                        push_names[jid] = cleaned

        chat_by_pk: dict[int, ImportedChat] = {}
        contacts_by_jid: dict[str, ImportedContact] = {}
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

        max_date_expr = "MAX(ZMESSAGEDATE)" if "ZMESSAGEDATE" in msg_cols else "0"
        if "ZMESSAGETYPE" in msg_cols:
            agg_sql = (
                f"SELECT ZCHATSESSION, COUNT(*), {max_date_expr} "
                "FROM ZWAMESSAGE "
                "WHERE ZMESSAGETYPE IN (0, 1, 2, 3, 4, 5, 8, 11, 15) "
                "GROUP BY ZCHATSESSION"
            )
        else:
            agg_sql = (
                f"SELECT ZCHATSESSION, COUNT(*), {max_date_expr} "
                "FROM ZWAMESSAGE "
                "GROUP BY ZCHATSESSION"
            )

        chat_stats: list[tuple[ImportedChat, int, int]] = []
        for chat_pk, count, max_date in conn.execute(agg_sql):
            if chat_pk is None or not count:
                continue
            chat = chat_by_pk.get(int(chat_pk))
            if chat is None:
                continue
            chat_stats.append((chat, int(count), _apple_ts(max_date)))
    finally:
        conn.close()

    return chat_stats, list(contacts_by_jid.values()), {}


def summarize_ios_folder_chats(path: str):
    """Fast chat summary for an extracted iOS WhatsApp folder."""
    chat_db, contacts_db, _root_dir = resolve_ios_folder(path)
    return summarize_ios_storage_chats(chat_db, contacts_db)


def summarize_ios_backup_chats(backup_dir: str, password: str = ""):
    """Fast chat summary for a Windows iTunes/Apple Devices backup without indexing media."""
    with IosBackupExtractor(backup_dir, password=password) as extractor:
        chat_db, contacts_db, _media_entries = extractor.extract_whatsapp_databases(
            include_media_index=False
        )
        return summarize_ios_storage_chats(chat_db, contacts_db)
