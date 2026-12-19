"""Unified local conversation import engine, pending queue, and safety backups."""

from __future__ import annotations

import dataclasses
import datetime
import errno
import json
import logging
import os
import shutil
import sqlite3
import time
from typing import Callable

from cryptography.fernet import Fernet, InvalidToken

from core.local_history_import.android_reader import open_android_source
from core.local_history_import.canonical import build_canonical_message, normalize_timestamp
from core.local_history_import.ios_reader import open_ios_backup_source, open_ios_folder_source
from core.local_history_import.jid_normalize import (
    clean_imported_name,
    normalize_jid,
    chat_aliases,
    resolve_chat_jid,
)
from core.local_history_import.models import (
    ALL_MEDIA_KINDS,
    ALL_SOURCES,
    ImportPreview,
    ImportRequest,
    ImportResult,
    LocalImportError,
    SafetyBackupInfo,
    SOURCE_ANDROID_BACKUP,
    SOURCE_EXPORT_TXT,
    SOURCE_IOS_BACKUP,
    SOURCE_IOS_FOLDER,
)
from core.local_history_import.txt_export_reader import open_txt_export_source
from core.media_cleaned import CleanedMediaIndex
from core.media_on_disk import stored_id

DB_NAME = "messages.db"
BACKUP_PREFIX = "messages.db.before-import-"
MANIFEST_SUFFIX = ".imported.json"
PENDING_IMPORT_FILE = "pending_local_import.enc"
PENDING_UNDO_FILE = "pending_local_import_undo.json"
LAST_IMPORT_FILE = "last_local_import.json"
FERNET_SIZE_FACTOR = 1.35
ESTIMATED_DB_BYTES_PER_MSG = 1200
MIN_SAFETY_MARGIN_BYTES = 50 * 1024 * 1024


def _is_no_space_error(exc: BaseException) -> bool:
    """Return True when *exc* represents an exhausted-disk condition."""
    if isinstance(exc, OSError):
        if exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) == 112:
            return True
    if isinstance(exc, sqlite3.Error) and "disk is full" in str(exc).lower():
        return True
    return False


def available_disk_bytes(own_dir: str) -> int:
    """Return free disk bytes on the filesystem holding *own_dir*, or ``-1``."""
    if not own_dir:
        return -1
    target = os.path.abspath(own_dir)
    if not os.path.exists(target):
        target = os.path.dirname(target) or target
    try:
        return int(shutil.disk_usage(target).free)
    except OSError:
        return -1


def estimate_required_bytes(own_dir: str, message_count: int, media_raw_bytes: int) -> int:
    """Estimate disk bytes needed for safety backup, DB growth, and Fernet media."""
    db_size = 0
    if own_dir:
        own_db = os.path.join(own_dir, DB_NAME)
        try:
            if os.path.isfile(own_db):
                db_size = os.path.getsize(own_db)
        except OSError:
            db_size = 0
    media_bytes = int(max(0, media_raw_bytes) * FERNET_SIZE_FACTOR)
    msg_bytes = max(0, message_count) * ESTIMATED_DB_BYTES_PER_MSG
    return db_size + media_bytes + msg_bytes + MIN_SAFETY_MARGIN_BYTES


def _utc_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _open_source(request: ImportRequest):
    kind = request.source_kind
    if kind == SOURCE_IOS_BACKUP:
        return open_ios_backup_source(request.source_path, password=request.secret)
    if kind == SOURCE_IOS_FOLDER:
        return open_ios_folder_source(request.source_path)
    if kind == SOURCE_ANDROID_BACKUP:
        return open_android_source(
            request.source_path, hex_key=request.secret, media_dir=request.media_dir
        )
    if kind == SOURCE_EXPORT_TXT:
        return open_txt_export_source(
            request.source_path,
            target_chat_jid=request.target_chat_jid,
            target_chat_name=request.target_chat_name,
            own_sender_name=request.own_sender_name,
        )
    raise LocalImportError("unsupported_format")


def _encrypt_json_str(fernet: Fernet, obj: dict) -> str:
    return fernet.encrypt(json.dumps(obj, ensure_ascii=False).encode("utf-8")).decode("ascii")


def _backup_sqlite_db(db_path: str, target_path: str) -> None:
    tmp_path = target_path + ".tmp"
    try:
        src = sqlite3.connect(db_path, timeout=15)
        try:
            dst = sqlite3.connect(tmp_path)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        os.replace(tmp_path, target_path)
    except Exception:
        _safe_unlink(tmp_path)
        raise


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}


def allowed_media_kinds(request: ImportRequest) -> frozenset[str]:
    """Return the normalized set of media kinds enabled by *request*."""
    if not request.include_media:
        return frozenset()
    return frozenset(k for k in request.media_kinds if k in ALL_MEDIA_KINDS)


def preview_import(
    request: ImportRequest,
    existing_chats: set[str] | None = None,
    lid_to_phone: dict[str, str] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    own_dir: str = "",
) -> ImportPreview:
    """Inspect *request* read-only and summarize chats, messages, and media counts."""
    allowed = allowed_media_kinds(request)
    try:
        chats, _contacts, source_lids, messages_iter, warnings = _open_source(request)
    except Exception as exc:
        if _is_no_space_error(exc):
            raise LocalImportError("no_space") from exc
        raise
    known_chats = set(existing_chats or ())
    merged_lids = dict(lid_to_phone or {})
    merged_lids.update(source_lids)

    chat_jids: set[str] = set()
    for c in chats:
        resolved = resolve_chat_jid(c.jid, known_chats, merged_lids)
        if resolved:
            chat_jids.add(resolved)

    msg_count = 0
    media_count = 0
    media_raw_bytes = 0
    earliest = 0
    latest = 0

    try:
        for item in messages_iter:
            if cancel_check is not None and cancel_check():
                raise LocalImportError("cancelled")
            resolved_chat = resolve_chat_jid(item.chat_jid, known_chats, merged_lids)
            if not resolved_chat or not item.msg_id:
                continue
            chat_jids.add(resolved_chat)
            msg_count += 1
            if (
                item.media is not None
                and item.media.loader is not None
                and item.media.kind in allowed
            ):
                media_count += 1
                media_raw_bytes += max(0, int(item.media.file_size or 0))
            ts = normalize_timestamp(item.timestamp)
            if ts > 0:
                earliest = ts if earliest == 0 else min(earliest, ts)
                latest = max(latest, ts)
    finally:
        close_iter = getattr(messages_iter, "close", None)
        if callable(close_iter):
            close_iter()

    estimated_bytes = estimate_required_bytes(own_dir, msg_count, media_raw_bytes)
    available_bytes = available_disk_bytes(own_dir) if own_dir else -1
    warning_list = list(warnings)
    if available_bytes >= 0 and estimated_bytes > available_bytes and "low_disk_space" not in warning_list:
        warning_list.append("low_disk_space")

    return ImportPreview(
        source_kind=request.source_kind,
        chat_count=len(chat_jids),
        message_count=msg_count,
        media_count=media_count,
        earliest_ts=earliest,
        latest_ts=latest,
        warnings=tuple(warning_list),
        estimated_bytes=estimated_bytes,
        available_bytes=available_bytes,
    )


def run_import(
    own_dir: str,
    key: bytes,
    request: ImportRequest,
    progress_cb: Callable[[int, int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> ImportResult:
    """Import messages, chats, contacts, and optional media into ``own_dir/messages.db``.

    Creates an atomic SQLite safety backup before modifying anything and never
    overwrites existing messages in ``messages.db``.
    """
    own_db = os.path.join(own_dir, DB_NAME)
    if not os.path.isfile(own_db):
        raise LocalImportError("no_own_database")
    if request.source_kind not in ALL_SOURCES:
        raise LocalImportError("unsupported_format")

    fernet = Fernet(key)
    allowed_media = allowed_media_kinds(request)
    cleaned_index = CleanedMediaIndex(lambda: os.path.join(own_dir, "media_cleaned.json"))
    try:
        chats, contacts, source_lids, messages_iter, _warnings = _open_source(request)
    except Exception as exc:
        if _is_no_space_error(exc):
            raise LocalImportError("no_space") from exc
        raise
    total_messages = len(messages_iter) if hasattr(messages_iter, "__len__") else 0

    backup_name = f"{BACKUP_PREFIX}{int(time.time())}"
    backup_path = os.path.join(own_dir, backup_name)
    while os.path.exists(backup_path):
        backup_name = f"{BACKUP_PREFIX}{int(time.time())}_{os.getpid()}"
        backup_path = os.path.join(own_dir, backup_name)
    try:
        _backup_sqlite_db(own_db, backup_path)
    except Exception as exc:
        close_iter = getattr(messages_iter, "close", None)
        if callable(close_iter):
            close_iter()
        _safe_unlink(backup_path)
        if _is_no_space_error(exc):
            raise LocalImportError("no_space") from exc
        raise

    created_media: list[str] = []
    added_messages = 0
    skipped_messages = 0
    added_chats = 0
    added_contacts = 0
    copied_media = 0
    skipped_media = 0
    inserted_messages: list[list[str]] = []
    inserted_contacts: list[str] = []
    inserted_chats: list[str] = []
    revived_chats: list[str] = []
    alias_cache: dict[str, tuple[str, ...]] = {}

    conn = sqlite3.connect(own_db, timeout=15, isolation_level=None)
    try:
        msg_cols = _table_columns(conn, "messages")
        contact_cols = _table_columns(conn, "contacts")
        has_starred = "starred" in msg_cols
        has_synced_to_phone = "synced_to_phone" in contact_cols

        existing_chats: set[str] = {
            row[0] for row in conn.execute("SELECT jid FROM chats").fetchall() if row[0]
        }
        lid_to_phone: dict[str, str] = {
            row[0]: row[1]
            for row in conn.execute("SELECT lid_jid, phone_jid FROM lid_mappings").fetchall()
            if row[0] and row[1]
        }
        for lid, phone in source_lids.items():
            nlid = normalize_jid(lid)
            nphone = normalize_jid(phone)
            if nlid.endswith("@lid") and nphone.endswith("@s.whatsapp.net"):
                lid_to_phone.setdefault(nlid, nphone)

        conn.execute("BEGIN IMMEDIATE")

        # 1. Insert LID mappings
        for lid, phone in lid_to_phone.items():
            conn.execute(
                "INSERT OR IGNORE INTO lid_mappings (lid_jid, phone_jid) VALUES (?, ?)",
                (lid, phone),
            )

        # 2. Insert contacts that do not exist yet
        now_iso = _utc_iso()
        for contact in contacts:
            cjid = resolve_chat_jid(contact.jid, existing_chats, lid_to_phone)
            if not cjid or cjid.endswith("@g.us"):
                continue
            cname = clean_imported_name(contact.name)
            cpush = clean_imported_name(contact.push_name)
            if not cname and not cpush:
                continue
            if has_synced_to_phone:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO contacts "
                    "(jid, remote_jid, name, push_name, profile_pic_url, is_saved, synced_to_phone, updated_at) "
                    "VALUES (?, ?, ?, ?, '', 0, 0, ?)",
                    (cjid, cjid, cname, cpush, now_iso),
                )
            else:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO contacts "
                    "(jid, remote_jid, name, push_name, profile_pic_url, is_saved, updated_at) "
                    "VALUES (?, ?, ?, ?, '', 0, ?)",
                    (cjid, cjid, cname, cpush, now_iso),
                )
            if cur.rowcount > 0:
                added_contacts += 1
                inserted_contacts.append(cjid)

        # Track metadata per chat for creating missing chat rows
        chat_meta: dict[str, dict] = {}
        for chat in chats:
            cjid = resolve_chat_jid(chat.jid, existing_chats, lid_to_phone)
            if cjid:
                chat_meta[cjid] = {
                    "name": chat.name,
                    "push_name": chat.push_name,
                    "is_group": chat.is_group or cjid.endswith("@g.us"),
                    "archived": chat.archived,
                }

        latest_msg_by_chat: dict[str, tuple[int, dict]] = {}
        processed = 0
        if progress_cb is not None:
            progress_cb(0, total_messages, 0)

        for item in messages_iter:
            if cancel_check is not None and cancel_check():
                raise LocalImportError("cancelled")

            resolved_chat = resolve_chat_jid(item.chat_jid, existing_chats, lid_to_phone)
            if not resolved_chat or not item.msg_id:
                continue

            resolved_part = ""
            if item.participant_jid:
                resolved_part = resolve_chat_jid(item.participant_jid, existing_chats, lid_to_phone)

            if resolved_chat not in chat_meta:
                chat_meta[resolved_chat] = {
                    "name": item.chat_name,
                    "push_name": "",
                    "is_group": item.is_group or resolved_chat.endswith("@g.us"),
                    "archived": False,
                }

            aliases = alias_cache.get(resolved_chat)
            if aliases is None:
                aliases = alias_cache[resolved_chat] = tuple(
                    chat_aliases(resolved_chat, lid_to_phone) or {resolved_chat}
                )
            marks = ",".join("?" * len(aliases))
            existing = conn.execute(
                f"SELECT message_type FROM messages WHERE message_id = ? AND remote_jid IN ({marks}) LIMIT 1",
                (item.msg_id, *aliases),
            ).fetchone()
            if existing:
                # The message stays as it is; only a missing attachment is restored.
                if item.media is not None and item.media.kind in allowed_media:
                    copied, skipped = _store_imported_media(
                        own_dir, fernet, cleaned_index, item.msg_id, str(existing[0] or ""),
                        item.media.loader, created_media,
                    )
                    copied_media += copied
                    skipped_media += skipped
                skipped_messages += 1
                processed += 1
                continue

            canonical = build_canonical_message(item, resolved_chat, resolved_part)
            ts = int(canonical["messageTimestamp"])
            msg_json = _encrypt_json_str(fernet, canonical)
            from_me = 1 if item.from_me else 0
            status = int(canonical.get("status", 0))
            starred = 1 if item.starred else 0
            mtype = str(canonical["messageType"])

            if has_starred:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO messages "
                    "(message_id, remote_jid, from_me, participant, message_type, message_json, timestamp, status, starred) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (item.msg_id, resolved_chat, from_me, resolved_part, mtype, msg_json, ts, status, starred),
                )
            else:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO messages "
                    "(message_id, remote_jid, from_me, participant, message_type, message_json, timestamp, status) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (item.msg_id, resolved_chat, from_me, resolved_part, mtype, msg_json, ts, status),
                )

            if cur.rowcount > 0:
                added_messages += 1
                inserted_messages.append([item.msg_id, resolved_chat])
                prev = latest_msg_by_chat.get(resolved_chat)
                if prev is None or ts >= prev[0]:
                    latest_msg_by_chat[resolved_chat] = (ts, canonical)

                if item.media is not None and item.media.kind in allowed_media:
                    copied, skipped = _store_imported_media(
                        own_dir, fernet, cleaned_index, item.msg_id, mtype,
                        item.media.loader, created_media,
                    )
                    copied_media += copied
                    skipped_media += skipped
            else:
                skipped_messages += 1

            processed += 1
            if progress_cb is not None and processed % 250 == 0:
                progress_cb(processed, total_messages, copied_media)

        # 3. Insert missing chat rows (and never touch unread_count or existing rows)
        for cjid, (last_ts, last_msg) in latest_msg_by_chat.items():
            meta = chat_meta.get(cjid, {})
            is_group = bool(meta.get("is_group", cjid.endswith("@g.us")))
            chat_type = "group" if is_group else "chat"
            last_enc = _encrypt_json_str(fernet, last_msg)
            if cjid not in existing_chats:
                clean_name = clean_imported_name(meta.get("name", ""), is_group=is_group)
                clean_push = "" if is_group else clean_imported_name(meta.get("push_name", ""))
                cur = conn.execute(
                    "INSERT OR IGNORE INTO chats "
                    "(jid, remote_jid, unread_count, push_name, name, archived, chat_type, last_message_json, t, updated_at) "
                    "VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        cjid,
                        cjid,
                        clean_push,
                        clean_name,
                        1 if meta.get("archived") else 0,
                        chat_type,
                        last_enc,
                        last_ts,
                        now_iso,
                    ),
                )
                if cur.rowcount > 0:
                    added_chats += 1
                    inserted_chats.append(cjid)
            else:
                cur = conn.execute(
                    "UPDATE chats SET last_message_json = ?, t = ?, updated_at = ? "
                    "WHERE jid = ? AND t = 0 AND (last_message_json IS NULL OR last_message_json = '')",
                    (last_enc, last_ts, now_iso, cjid),
                )
                if cur.rowcount > 0:
                    revived_chats.append(cjid)

        conn.execute("COMMIT")
    except Exception as exc:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        _cleanup_paths(created_media)
        _safe_unlink(backup_path)
        if _is_no_space_error(exc):
            raise LocalImportError("no_space") from exc
        raise
    finally:
        close_iter = getattr(messages_iter, "close", None)
        if callable(close_iter):
            close_iter()
        conn.close()

    _write_import_manifest(
        backup_path, inserted_messages, inserted_contacts, inserted_chats, revived_chats
    )

    if progress_cb is not None:
        final_total = max(total_messages, added_messages + skipped_messages)
        progress_cb(final_total, final_total, copied_media)

    result = ImportResult(
        added_messages=added_messages,
        skipped_messages=skipped_messages,
        added_chats=added_chats,
        added_contacts=added_contacts,
        copied_media=copied_media,
        skipped_media=skipped_media,
        backup_filename=backup_name,
    )
    _write_last_import_summary(own_dir, request.source_kind, result)
    logging.info(
        "[local-import] source=%s added_messages=%d skipped=%d chats=%d media=%d",
        request.source_kind, added_messages, skipped_messages, added_chats, copied_media,
    )
    return result


def _store_imported_media(
    own_dir: str,
    fernet: Fernet,
    cleaned_index: CleanedMediaIndex,
    msg_id: str,
    message_type: str,
    loader: Callable[[], bytes | None] | None,
    created_paths: list[str],
) -> tuple[int, int]:
    if loader is None:
        return 0, 1
    media_id = stored_id(msg_id)
    if not media_id:
        return 0, 1
    if cleaned_index.contains(media_id):
        return 0, 1

    if message_type == "audioMessage":
        rel_dir, ext = "voice_messages", ".msv"
    else:
        rel_dir, ext = "media", ".wzmedia"
    target_dir = os.path.join(own_dir, rel_dir)
    target = os.path.join(target_dir, f"{media_id}{ext}")
    if os.path.isfile(target):
        return 0, 0

    raw = loader()
    if not raw:
        return 0, 1

    os.makedirs(target_dir, exist_ok=True)
    tmp = target + ".tmp"
    encrypted = fernet.encrypt(raw)
    try:
        with open(tmp, "wb") as stream:
            stream.write(encrypted)
        os.replace(tmp, target)
    except Exception:
        _safe_unlink(tmp)
        raise
    created_paths.append(target)
    return 1, 0


def _manifest_path(backup_path: str) -> str:
    return backup_path + MANIFEST_SUFFIX


def _write_import_manifest(
    backup_path: str,
    messages: list[list[str]],
    contacts: list[str],
    chats: list[str],
    revived: list[str],
) -> None:
    """Record what an import added so undo can remove only that."""
    path = _manifest_path(backup_path)
    try:
        with open(path + ".tmp", "w", encoding="utf-8") as stream:
            json.dump(
                {"messages": messages, "contacts": contacts, "chats": chats, "revived": revived},
                stream,
            )
        os.replace(path + ".tmp", path)
    except OSError:
        logging.warning("[local-import] Could not write the import manifest")
        _safe_unlink(path + ".tmp")


def _undo_from_manifest(own_db: str, manifest_path: str) -> bool:
    """Delete only the rows the import added; False if the manifest is unusable."""
    try:
        with open(manifest_path, encoding="utf-8") as stream:
            data = json.load(stream)
        messages = [(str(m[0]), str(m[1])) for m in data["messages"]]
        contacts = [str(c) for c in data["contacts"]]
        chats = [str(c) for c in data["chats"]]
        revived = [str(c) for c in data.get("revived", [])]
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return False
    conn = sqlite3.connect(own_db, timeout=15, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.executemany("DELETE FROM messages WHERE message_id = ? AND remote_jid = ?", messages)
        conn.executemany("DELETE FROM contacts WHERE jid = ?", [(c,) for c in contacts])
        for chat in chats:
            conn.execute(
                "DELETE FROM chats WHERE jid = ? "
                "AND NOT EXISTS (SELECT 1 FROM messages WHERE remote_jid = ?)",
                (chat, chat),
            )
        # Empty chats that only got a preview/time from the import go back to empty.
        for chat in revived:
            conn.execute(
                "UPDATE chats SET last_message_json = '', t = 0 WHERE jid = ? "
                "AND NOT EXISTS (SELECT 1 FROM messages WHERE remote_jid = ?)",
                (chat, chat),
            )
        conn.execute("COMMIT")
    except sqlite3.Error:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False
    finally:
        conn.close()
    return True


def _cleanup_paths(paths: list[str]) -> None:
    for path in paths:
        _safe_unlink(path)


def _safe_unlink(path: str) -> None:
    try:
        if path and os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass


def _write_last_import_summary(own_dir: str, source_kind: str, result: ImportResult) -> None:
    path = os.path.join(own_dir, LAST_IMPORT_FILE)
    tmp = path + ".tmp"
    payload = {
        "source_kind": source_kind,
        "timestamp": int(time.time()),
        "added_messages": result.added_messages,
        "skipped_messages": result.skipped_messages,
        "added_chats": result.added_chats,
        "added_contacts": result.added_contacts,
        "copied_media": result.copied_media,
        "backup_filename": result.backup_filename,
    }
    try:
        with open(tmp, "w", encoding="utf-8") as stream:
            json.dump(payload, stream)
        os.replace(tmp, path)
    except OSError:
        _safe_unlink(tmp)


# ── Pending startup requests (encrypted for secrets safety) ───────────────────


def request_pending_import(own_dir: str, key: bytes, request: ImportRequest) -> None:
    """Persist an import request encrypted with *key* for the next account startup."""
    os.makedirs(own_dir, exist_ok=True)
    path = os.path.join(own_dir, PENDING_IMPORT_FILE)
    tmp = path + ".tmp"
    token = Fernet(key).encrypt(json.dumps(dataclasses.asdict(request)).encode("utf-8"))
    with open(tmp, "wb") as stream:
        stream.write(token)
    os.replace(tmp, path)


def has_pending_import(own_dir: str) -> bool:
    return os.path.isfile(os.path.join(own_dir, PENDING_IMPORT_FILE))


def consume_pending_import(own_dir: str, key: bytes) -> ImportRequest | None:
    """Read and immediately delete the queued import request."""
    path = os.path.join(own_dir, PENDING_IMPORT_FILE)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as stream:
            token = stream.read()
    except OSError:
        return None
    finally:
        _safe_unlink(path)

    try:
        data = json.loads(Fernet(key).decrypt(token).decode("utf-8"))
        if isinstance(data, dict) and "media_kinds" in data:
            raw_kinds = data["media_kinds"]
            data["media_kinds"] = tuple(raw_kinds) if isinstance(raw_kinds, list) else ALL_MEDIA_KINDS
        return ImportRequest(**data)
    except (InvalidToken, ValueError, TypeError):
        logging.warning("[local-import] Could not read pending import request")
        return None


# ── Safety backup listing, deletion, and undo ─────────────────────────────────


def _validate_backup_filename(own_dir: str, filename: str) -> str:
    if not filename or os.path.basename(filename) != filename or not filename.startswith(BACKUP_PREFIX):
        raise LocalImportError("backup_not_found")
    candidate = os.path.join(own_dir, filename)
    if not os.path.isfile(candidate):
        raise LocalImportError("backup_not_found")
    return candidate


def list_safety_backups(own_dir: str) -> list[SafetyBackupInfo]:
    """Return pre-import database backups in *own_dir*, newest first."""
    if not own_dir or not os.path.isdir(own_dir):
        return []
    items: list[SafetyBackupInfo] = []
    try:
        names = os.listdir(own_dir)
    except OSError:
        return []
    for name in names:
        if not name.startswith(BACKUP_PREFIX) or name.endswith((".tmp", MANIFEST_SUFFIX)):
            continue
        full = os.path.join(own_dir, name)
        if not os.path.isfile(full):
            continue
        try:
            st = os.stat(full)
        except OSError:
            continue
        suffix = name[len(BACKUP_PREFIX):].split("_", 1)[0]
        try:
            created_ts = int(suffix)
        except ValueError:
            created_ts = int(st.st_mtime)
        items.append(SafetyBackupInfo(
            path=full,
            filename=name,
            created_ts=created_ts,
            size_bytes=int(st.st_size),
        ))
    items.sort(key=lambda b: b.created_ts, reverse=True)
    return items


def delete_safety_backup(own_dir: str, filename: str) -> int:
    """Delete a pre-import safety backup and return the freed bytes."""
    target = _validate_backup_filename(own_dir, filename)
    size = os.path.getsize(target)
    os.remove(target)
    _safe_unlink(_manifest_path(target))
    logging.info("[local-import] deleted safety backup %s (%d bytes)", filename, size)
    return int(size)


def request_pending_undo(own_dir: str, backup_filename: str) -> None:
    """Queue restoring *backup_filename* at the next account startup."""
    _validate_backup_filename(own_dir, backup_filename)
    path = os.path.join(own_dir, PENDING_UNDO_FILE)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as stream:
        json.dump({"backup_filename": backup_filename}, stream)
    os.replace(tmp, path)


def consume_pending_undo(own_dir: str) -> str | None:
    path = os.path.join(own_dir, PENDING_UNDO_FILE)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError):
        return None
    finally:
        _safe_unlink(path)
    name = data.get("backup_filename") if isinstance(data, dict) else None
    return str(name) if isinstance(name, str) and name else None


def undo_import_from_backup(own_dir: str, backup_filename: str) -> None:
    """Restore ``messages.db`` from *backup_filename* after verifying integrity."""
    backup_path = _validate_backup_filename(own_dir, backup_filename)
    check_conn = sqlite3.connect(backup_path)
    try:
        row = check_conn.execute("PRAGMA quick_check").fetchone()
        if not row or str(row[0]).lower() != "ok":
            raise LocalImportError("backup_corrupt")
    except sqlite3.Error as exc:
        raise LocalImportError("backup_corrupt") from exc
    finally:
        check_conn.close()

    own_db = os.path.join(own_dir, DB_NAME)
    manifest = _manifest_path(backup_path)
    # Prefer removing only what the import added, so messages received since
    # then survive; fall back to the full restore for older backups.
    if os.path.isfile(manifest) and os.path.isfile(own_db) and _undo_from_manifest(own_db, manifest):
        _safe_unlink(manifest)
        _safe_unlink(backup_path)
        logging.info("[local-import] removed imported rows (%s)", backup_filename)
        return
    tmp_db = own_db + ".restore.tmp"
    _backup_sqlite_db(backup_path, tmp_db)

    for suffix in ("-wal", "-shm"):
        _safe_unlink(own_db + suffix)
    os.replace(tmp_db, own_db)
    _safe_unlink(backup_path)
    logging.info("[local-import] restored database from %s", backup_filename)
