"""Unified local conversation import engine, pending queue, and safety backups."""

from __future__ import annotations

import dataclasses
import datetime
import errno
import inspect
import json
import logging
import os
import shutil
import sqlite3
import time
from typing import Callable

from cryptography.fernet import Fernet, InvalidToken

from core.local_history_import.android_reader import (
    clear_android_decrypted_db_cache,
    open_android_source,
    summarize_android_chats,
    summarize_android_preview,
)
from core.local_history_import.canonical import build_canonical_message, normalize_timestamp
from core.local_history_import.filters import (
    chat_matches_scope,
    expand_selected_chat_jids,
    has_active_filters,
    media_matches_direction,
    message_matches_period,
)
from core.local_history_import.ios_backup_crypto import clear_ios_extracted_db_cache
from core.local_history_import.ios_reader import (
    open_ios_backup_source,
    open_ios_folder_source,
    summarize_ios_backup_chats,
    summarize_ios_backup_preview,
    summarize_ios_folder_chats,
    summarize_ios_folder_preview,
)
from core.local_history_import.jid_normalize import (
    LidIndex,
    clean_imported_name,
    normalize_jid,
    chat_aliases,
    resolve_chat_jid,
    resolve_storage_jid,
)
from core.local_history_import.models import (
    ALL_CHAT_SCOPES,
    ALL_MEDIA_DIRECTIONS,
    ALL_MEDIA_KINDS,
    ALL_SOURCES,
    CHAT_SCOPE_ALL,
    ImportPreview,
    ImportRequest,
    ImportResult,
    LocalImportError,
    MEDIA_DIRECTION_ALL,
    MEDIA_KIND_AUDIO,
    SafetyBackupInfo,
    SOURCE_ANDROID_BACKUP,
    SOURCE_EXPORT_TXT,
    SOURCE_IOS_BACKUP,
    SOURCE_IOS_FOLDER,
    SourceChatSummary,
)
from core.local_history_import.txt_export_reader import open_txt_export_source
from core.media_cleaned import CleanedMediaIndex
from core.media_on_disk import stored_id
from core.utils import encrypt

DB_NAME = "messages.db"
BACKUP_PREFIX = "messages.db.before-import-"
MANIFEST_SUFFIX = ".imported.json"
PENDING_IMPORT_FILE = "pending_local_import.enc"
PENDING_UNDO_FILE = "pending_local_import_undo.json"
LAST_IMPORT_FILE = "last_local_import.json"
MAX_SAFETY_BACKUPS = 3
FERNET_SIZE_FACTOR = 1.35
ESTIMATED_DB_BYTES_PER_MSG = 1200
MIN_SAFETY_MARGIN_BYTES = 50 * 1024 * 1024


def release_decrypted_caches() -> None:
    """Delete the decrypted copies of phone backups kept in %TEMP%.

    Reading an encrypted iPhone backup or an Android .crypt15 leaves the
    whole decrypted WhatsApp database in a cached temp folder, so the
    dialog's previews do not decrypt it again. Their atexit hooks never run
    because WinZapp ends with os._exit(), so every path that is done with
    the backup calls this instead. Never raises.
    """
    for clear in (clear_ios_extracted_db_cache, clear_android_decrypted_db_cache):
        try:
            clear()
        except Exception:
            logging.warning("[local-import] releasing a decrypted cache failed", exc_info=True)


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


def _peek_own_db_identities(own_db: str) -> tuple[set[str], dict[str, str]]:
    """Read existing chat JIDs and LID mappings before opening a filtered source."""
    existing_chats: set[str] = set()
    lid_to_phone: dict[str, str] = {}
    conn = sqlite3.connect(own_db, timeout=15)
    try:
        try:
            existing_chats = {
                row[0] for row in conn.execute("SELECT jid FROM chats").fetchall() if row[0]
            }
        except sqlite3.Error:
            pass
        try:
            lid_to_phone = {
                row[0]: row[1]
                for row in conn.execute("SELECT lid_jid, phone_jid FROM lid_mappings").fetchall()
                if row[0] and row[1]
            }
        except sqlite3.Error:
            pass
    finally:
        conn.close()
    return existing_chats, lid_to_phone


def _open_source(
    request: ImportRequest,
    *,
    existing_chats: set[str] | None = None,
    lid_to_phone: dict[str, str] | None = None,
    for_preview: bool = False,
    cancel_check: Callable[[], bool] | None = None,
):
    kind = request.source_kind
    allowed = allowed_media_kinds(request)
    include_media = bool(allowed)
    filter_kwargs = dict(
        include_media=include_media,
        chat_scope=request.chat_scope,
        selected_chat_jids=request.selected_chat_jids,
        date_from_ts=request.date_from_ts,
        date_to_ts=request.date_to_ts,
        existing_chats=existing_chats,
        lid_to_phone=lid_to_phone,
        for_preview=for_preview,
        cancel_check=cancel_check,
    )
    if kind == SOURCE_IOS_BACKUP:
        return open_ios_backup_source(
            request.source_path,
            password=request.secret,
            allowed_media_kinds=allowed,
            media_direction=request.media_direction,
            **filter_kwargs,
        )
    if kind == SOURCE_IOS_FOLDER:
        return open_ios_folder_source(
            request.source_path,
            allowed_media_kinds=allowed,
            media_direction=request.media_direction,
            **filter_kwargs,
        )
    if kind == SOURCE_ANDROID_BACKUP:
        return open_android_source(
            request.source_path,
            hex_key=request.secret,
            media_dir=request.media_dir,
            allowed_media_kinds=allowed,
            media_direction=request.media_direction,
            **filter_kwargs,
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


def _safe_display_fallback(jid: str, lid_to_phone: dict[str, str]) -> str:
    """The phone number of an unnamed chat, or ``""``.

    An ``@lid`` chat shows the phone number it maps to. Groups and unmapped
    LIDs get ``""``, which the picker labels "Unnamed group" or "Unnamed
    contact": their JID's digits look like a phone number and are not one.
    """
    jid = normalize_jid(jid or "")
    if jid.endswith("@lid"):
        jid = normalize_jid((lid_to_phone or {}).get(jid, ""))
    user, _, domain = jid.partition("@")
    return f"+{user}" if domain == "s.whatsapp.net" and user.isdigit() else ""


def _summarize_source_chats_fast(
    request: ImportRequest,
    *,
    cancel_check: Callable[[], bool] | None = None,
    progress_cb: Callable[[int], None] | None = None,
):
    kind = request.source_kind
    if kind == SOURCE_IOS_BACKUP:
        return summarize_ios_backup_chats(
            request.source_path,
            password=request.secret,
            cancel_check=cancel_check,
            progress_cb=progress_cb,
        )
    if kind == SOURCE_IOS_FOLDER:
        return summarize_ios_folder_chats(
            request.source_path,
            cancel_check=cancel_check,
            progress_cb=progress_cb,
        )
    if kind == SOURCE_ANDROID_BACKUP:
        return summarize_android_chats(
            request.source_path,
            hex_key=request.secret,
            cancel_check=cancel_check,
            progress_cb=progress_cb,
        )
    return None


def _make_progress_emitter(progress_cb):
    if progress_cb is None:
        return None
    accepts_matched = False
    try:
        sig = inspect.signature(progress_cb)
        params = list(sig.parameters.values())
        if any(p.kind is inspect.Parameter.VAR_POSITIONAL for p in params):
            accepts_matched = True
        else:
            positional = [
                p for p in params
                if p.kind in (
                    inspect.Parameter.POSITIONAL_ONLY,
                    inspect.Parameter.POSITIONAL_OR_KEYWORD,
                )
            ]
            accepts_matched = len(positional) >= 4
    except (TypeError, ValueError):
        accepts_matched = False

    def _emit(processed: int, total: int, copied_media: int, matched: int) -> None:
        if accepts_matched:
            progress_cb(processed, total, copied_media, matched)
        else:
            progress_cb(processed, total, copied_media)

    return _emit


def list_source_chats(
    request: ImportRequest,
    existing_chats: set[str] | None = None,
    lid_to_phone: dict[str, str] | None = None,
    existing_chat_names: dict[str, str] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    progress_cb: Callable[[int], None] | None = None,
) -> list[SourceChatSummary]:
    """Scan *request* read-only and return clean chat summaries with message counts."""
    if cancel_check is not None and cancel_check():
        raise LocalImportError("cancelled")
    if progress_cb is not None:
        progress_cb(0)

    known_chats = set(existing_chats or ())
    merged_lids = dict(lid_to_phone or {})
    names: dict[str, str] = {}
    group_flags: dict[str, bool] = {}
    counts: dict[str, int] = {}
    last_ts_map: dict[str, int] = {}
    aliases_by_chat: dict[str, set[str]] = {}

    def _record_alias(resolved_jid: str, raw_jid: str) -> None:
        bucket = aliases_by_chat.setdefault(resolved_jid, {resolved_jid})
        norm_raw = normalize_jid(raw_jid or "")
        if norm_raw:
            bucket.add(norm_raw)

    try:
        fast = _summarize_source_chats_fast(
            request, cancel_check=cancel_check, progress_cb=progress_cb
        )
    except Exception as exc:
        if _is_no_space_error(exc):
            raise LocalImportError("no_space") from exc
        raise

    if cancel_check is not None and cancel_check():
        raise LocalImportError("cancelled")

    if fast is not None:
        chat_stats, contacts, source_lids = fast
        merged_lids.update(source_lids)
        lid_index = LidIndex(merged_lids)

        if isinstance(existing_chat_names, dict):
            for raw_jid, raw_name in existing_chat_names.items():
                resolved = resolve_chat_jid(str(raw_jid or ""), known_chats, merged_lids, lid_index)
                if not resolved:
                    continue
                is_grp = resolved.endswith("@g.us")
                cleaned = clean_imported_name(raw_name, is_group=is_grp)
                if cleaned and "@" not in cleaned:
                    names.setdefault(resolved, cleaned)

        for contact in contacts:
            resolved = resolve_chat_jid(contact.jid, known_chats, merged_lids, lid_index)
            if not resolved or resolved.endswith("@g.us"):
                continue
            cleaned = clean_imported_name(contact.name) or clean_imported_name(contact.push_name)
            if cleaned and "@" not in cleaned:
                names.setdefault(resolved, cleaned)

        for chat, cnt, max_ts in chat_stats:
            if cancel_check is not None and cancel_check():
                raise LocalImportError("cancelled")
            if cnt <= 0:
                continue
            resolved = resolve_chat_jid(chat.jid, known_chats, merged_lids, lid_index)
            if not resolved:
                continue
            _record_alias(resolved, chat.jid)
            is_grp = bool(chat.is_group or resolved.endswith("@g.us"))
            group_flags[resolved] = group_flags.get(resolved, False) or is_grp
            cleaned = clean_imported_name(chat.name, is_group=is_grp) or clean_imported_name(
                chat.push_name, is_group=is_grp
            )
            if cleaned and "@" not in cleaned:
                names[resolved] = cleaned
            counts[resolved] = counts.get(resolved, 0) + int(cnt)
            ts = normalize_timestamp(max_ts)
            if ts > last_ts_map.get(resolved, 0):
                last_ts_map[resolved] = ts
    else:
        try:
            chats, contacts, source_lids, messages_iter, _warnings = _open_source(request)
        except Exception as exc:
            if _is_no_space_error(exc):
                raise LocalImportError("no_space") from exc
            raise

        merged_lids.update(source_lids)
        lid_index = LidIndex(merged_lids)

        if isinstance(existing_chat_names, dict):
            for raw_jid, raw_name in existing_chat_names.items():
                resolved = resolve_chat_jid(str(raw_jid or ""), known_chats, merged_lids, lid_index)
                if not resolved:
                    continue
                is_grp = resolved.endswith("@g.us")
                cleaned = clean_imported_name(raw_name, is_group=is_grp)
                if cleaned and "@" not in cleaned:
                    names.setdefault(resolved, cleaned)

        for contact in contacts:
            resolved = resolve_chat_jid(contact.jid, known_chats, merged_lids, lid_index)
            if not resolved or resolved.endswith("@g.us"):
                continue
            cleaned = clean_imported_name(contact.name) or clean_imported_name(contact.push_name)
            if cleaned and "@" not in cleaned:
                names.setdefault(resolved, cleaned)

        for chat in chats:
            resolved = resolve_chat_jid(chat.jid, known_chats, merged_lids, lid_index)
            if not resolved:
                continue
            _record_alias(resolved, chat.jid)
            is_grp = bool(chat.is_group or resolved.endswith("@g.us"))
            group_flags[resolved] = is_grp
            cleaned = clean_imported_name(chat.name, is_group=is_grp) or clean_imported_name(
                chat.push_name, is_group=is_grp
            )
            if cleaned and "@" not in cleaned:
                names[resolved] = cleaned

        try:
            for item in messages_iter:
                if cancel_check is not None and cancel_check():
                    raise LocalImportError("cancelled")
                resolved_chat = resolve_chat_jid(item.chat_jid, known_chats, merged_lids, lid_index)
                if not resolved_chat or not item.msg_id:
                    continue
                _record_alias(resolved_chat, item.chat_jid)
                is_grp = bool(item.is_group or resolved_chat.endswith("@g.us"))
                group_flags[resolved_chat] = group_flags.get(resolved_chat, False) or is_grp
                if resolved_chat not in names:
                    cleaned = clean_imported_name(item.chat_name, is_group=is_grp)
                    if cleaned and "@" not in cleaned:
                        names[resolved_chat] = cleaned
                counts[resolved_chat] = counts.get(resolved_chat, 0) + 1
                ts = normalize_timestamp(item.timestamp)
                if ts > last_ts_map.get(resolved_chat, 0):
                    last_ts_map[resolved_chat] = ts
        finally:
            close_iter = getattr(messages_iter, "close", None)
            if callable(close_iter):
                close_iter()

    if not counts:
        raise LocalImportError("no_messages")

    summaries = []
    for cjid, cnt in counts.items():
        if cnt <= 0:
            continue
        summary_aliases = set(aliases_by_chat.get(cjid, ()))
        summary_aliases.update(chat_aliases(cjid, merged_lids, lid_index) or ())
        summary_aliases.add(cjid)
        summaries.append(
            SourceChatSummary(
                jid=cjid,
                display_name=names.get(cjid) or _safe_display_fallback(cjid, merged_lids),
                is_group=bool(group_flags.get(cjid, cjid.endswith("@g.us"))),
                message_count=cnt,
                last_ts=last_ts_map.get(cjid, 0),
                aliases=tuple(sorted(summary_aliases)),
            )
        )
    summaries.sort(key=lambda s: (-s.last_ts, -s.message_count, s.display_name.casefold()))
    if progress_cb is not None:
        progress_cb(100)
    return summaries


def _raise_empty_selection_error(
    request: ImportRequest,
    source_msg_count: int,
    period_matched_count: int,
    source_earliest: int,
    source_latest: int,
) -> None:
    if source_msg_count == 0:
        raise LocalImportError("no_messages")
    has_period = request.date_from_ts > 0 or request.date_to_ts > 0
    if has_period and period_matched_count == 0:
        raise LocalImportError(
            "no_messages_in_period",
            earliest_ts=source_earliest,
            latest_ts=source_latest,
        )
    raise LocalImportError(
        "no_messages_for_filters",
        earliest_ts=source_earliest,
        latest_ts=source_latest,
    )


def _summarize_source_preview_fast(
    request: ImportRequest,
    *,
    allowed: frozenset[str],
    existing_chats: set[str] | None,
    lid_to_phone: dict[str, str] | None,
    filters_active: bool,
    cancel_check: Callable[[], bool] | None,
    progress_cb: Callable[[int], None] | None = None,
):
    common = dict(
        allowed_media_kinds=allowed,
        media_direction=request.media_direction,
        chat_scope=request.chat_scope,
        selected_chat_jids=request.selected_chat_jids,
        date_from_ts=request.date_from_ts,
        date_to_ts=request.date_to_ts,
        existing_chats=existing_chats,
        lid_to_phone=lid_to_phone,
        filters_active=filters_active,
        cancel_check=cancel_check,
        progress_cb=progress_cb,
    )
    kind = request.source_kind
    if kind == SOURCE_IOS_BACKUP:
        return summarize_ios_backup_preview(
            request.source_path, password=request.secret, **common
        )
    if kind == SOURCE_IOS_FOLDER:
        return summarize_ios_folder_preview(request.source_path, **common)
    if kind == SOURCE_ANDROID_BACKUP:
        return summarize_android_preview(
            request.source_path,
            hex_key=request.secret,
            media_dir=request.media_dir,
            **common,
        )
    return None


def preview_import(
    request: ImportRequest,
    existing_chats: set[str] | None = None,
    lid_to_phone: dict[str, str] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    own_dir: str = "",
    progress_cb: Callable[[int], None] | None = None,
) -> ImportPreview:
    """Inspect *request* read-only and summarize chats, messages, and media counts."""
    allowed = allowed_media_kinds(request)
    filters_active = has_active_filters(request)
    if progress_cb is not None:
        progress_cb(0)
    try:
        fast_preview = _summarize_source_preview_fast(
            request,
            allowed=allowed,
            existing_chats=existing_chats,
            lid_to_phone=lid_to_phone,
            filters_active=filters_active,
            cancel_check=cancel_check,
            progress_cb=progress_cb,
        )
    except Exception as exc:
        if _is_no_space_error(exc):
            raise LocalImportError("no_space") from exc
        raise

    if fast_preview is not None:
        (
            chat_total,
            msg_count,
            media_count,
            media_raw_bytes,
            earliest,
            latest,
            source_msg_count,
            source_earliest,
            source_latest,
            period_matched_count,
            warnings,
        ) = fast_preview
        if msg_count == 0 and filters_active:
            _raise_empty_selection_error(
                request,
                source_msg_count,
                period_matched_count,
                source_earliest,
                source_latest,
            )
        estimated_bytes = estimate_required_bytes(own_dir, msg_count, media_raw_bytes)
        available_bytes = available_disk_bytes(own_dir) if own_dir else -1
        warning_list = list(warnings)
        if (
            available_bytes >= 0
            and estimated_bytes > available_bytes
            and "low_disk_space" not in warning_list
        ):
            warning_list.append("low_disk_space")
        return ImportPreview(
            source_kind=request.source_kind,
            chat_count=chat_total,
            message_count=msg_count,
            media_count=media_count,
            earliest_ts=earliest,
            latest_ts=latest,
            warnings=tuple(warning_list),
            estimated_bytes=estimated_bytes,
            available_bytes=available_bytes,
            source_earliest_ts=source_earliest,
            source_latest_ts=source_latest,
            source_message_count=source_msg_count,
        )

    try:
        chats, _contacts, source_lids, messages_iter, warnings = _open_source(
            request,
            existing_chats=existing_chats,
            lid_to_phone=lid_to_phone,
            for_preview=True,
            cancel_check=cancel_check,
        )
    except Exception as exc:
        if _is_no_space_error(exc):
            raise LocalImportError("no_space") from exc
        raise
    known_chats = set(existing_chats or ())
    merged_lids = dict(lid_to_phone or {})
    merged_lids.update(source_lids)
    lid_index = LidIndex(merged_lids)
    expanded_selected = expand_selected_chat_jids(
        request.selected_chat_jids, known_chats, merged_lids
    )

    chat_group_flags: dict[str, bool] = {}
    chat_jids: set[str] = set()
    for c in chats:
        resolved = resolve_chat_jid(c.jid, known_chats, merged_lids, lid_index)
        if resolved:
            chat_group_flags[resolved] = bool(c.is_group or resolved.endswith("@g.us"))
            if not filters_active:
                chat_jids.add(resolved)

    iter_source_count = int(getattr(messages_iter, "source_message_count", 0) or 0)
    iter_source_earliest = int(getattr(messages_iter, "source_earliest_ts", 0) or 0)
    iter_source_latest = int(getattr(messages_iter, "source_latest_ts", 0) or 0)
    iter_period_has_matches = getattr(messages_iter, "period_has_matches", None)

    source_msg_count = 0
    source_earliest = iter_source_earliest
    source_latest = iter_source_latest
    period_matched_count = 0
    msg_count = 0
    media_count = 0
    media_raw_bytes = 0
    earliest = 0
    latest = 0
    seen_rows = 0
    iter_total = len(messages_iter) if hasattr(messages_iter, "__len__") else 0
    if progress_cb is not None:
        progress_cb(15)

    try:
        for item in messages_iter:
            seen_rows += 1
            if seen_rows % 2000 == 0:
                if progress_cb is not None and iter_total > 0:
                    progress_cb(15 + min(80, int(seen_rows * 80 / iter_total)))
                time.sleep(0)
            if cancel_check is not None and cancel_check():
                raise LocalImportError("cancelled")
            resolved_chat = resolve_chat_jid(item.chat_jid, known_chats, merged_lids, lid_index)
            if not resolved_chat or not item.msg_id:
                continue
            ts = normalize_timestamp(item.timestamp)
            source_msg_count += 1
            if ts > 0:
                source_earliest = ts if source_earliest == 0 else min(source_earliest, ts)
                source_latest = max(source_latest, ts)

            if not message_matches_period(ts, request.date_from_ts, request.date_to_ts):
                continue
            period_matched_count += 1

            is_group = bool(
                item.is_group
                or chat_group_flags.get(resolved_chat, False)
                or resolved_chat.endswith("@g.us")
            )
            if not chat_matches_scope(
                resolved_chat, is_group, request.chat_scope, expanded_selected, request.source_kind
            ):
                continue

            chat_jids.add(resolved_chat)
            msg_count += 1
            if (
                item.media is not None
                and item.media.loader is not None
                and item.media.kind in allowed
                and media_matches_direction(item.from_me, request.media_direction)
            ):
                media_count += 1
                media_raw_bytes += max(0, int(item.media.file_size or 0))
            if ts > 0:
                earliest = ts if earliest == 0 else min(earliest, ts)
                latest = max(latest, ts)
    finally:
        close_iter = getattr(messages_iter, "close", None)
        if callable(close_iter):
            close_iter()
    if progress_cb is not None:
        progress_cb(100)

    if iter_source_count > source_msg_count:
        source_msg_count = iter_source_count
    if period_matched_count == 0 and iter_period_has_matches is True:
        period_matched_count = 1

    if msg_count == 0 and filters_active:
        _raise_empty_selection_error(
            request, source_msg_count, period_matched_count, source_earliest, source_latest
        )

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
        source_earliest_ts=source_earliest,
        source_latest_ts=source_latest,
        source_message_count=source_msg_count,
    )


def run_import(
    own_dir: str,
    key: bytes,
    request: ImportRequest,
    progress_cb: Callable[..., None] | None = None,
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
    peek_chats, peek_lids = _peek_own_db_identities(own_db)
    try:
        chats, contacts, source_lids, messages_iter, _warnings = _open_source(
            request,
            existing_chats=peek_chats,
            lid_to_phone=peek_lids,
            for_preview=False,
            cancel_check=cancel_check,
        )
    except Exception as exc:
        if _is_no_space_error(exc):
            raise LocalImportError("no_space") from exc
        raise
    total_messages = len(messages_iter) if hasattr(messages_iter, "__len__") else 0
    iter_source_count = int(getattr(messages_iter, "source_message_count", 0) or 0)
    iter_source_earliest = int(getattr(messages_iter, "source_earliest_ts", 0) or 0)
    iter_source_latest = int(getattr(messages_iter, "source_latest_ts", 0) or 0)
    iter_period_has_matches = getattr(messages_iter, "period_has_matches", None)
    progress_step = (
        250
        if total_messages > 2500
        else (max(1, total_messages // 40) if total_messages > 0 else 250)
    )

    base_ts = int(time.time())
    backup_name = f"{BACKUP_PREFIX}{base_ts}"
    backup_path = os.path.join(own_dir, backup_name)
    suffix_n = 0
    while os.path.exists(backup_path):
        suffix_n += 1
        backup_name = f"{BACKUP_PREFIX}{base_ts}_{os.getpid()}_{suffix_n}"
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
    alias_cache: dict[tuple[str, str], tuple[str, ...]] = {}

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
        lid_index = LidIndex(lid_to_phone)

        conn.execute("BEGIN IMMEDIATE")

        existing_msg_jids: set[str] = set()
        mjid_cur = conn.execute("SELECT DISTINCT remote_jid FROM messages")
        try:
            for row in mjid_cur.fetchall():
                if row[0]:
                    existing_msg_jids.add(row[0])
        finally:
            mjid_cur.close()

        serialized_msg_jids: set[str] = set()
        smjid_cur = conn.execute(
            "SELECT DISTINCT remote_jid FROM messages "
            "WHERE message_id LIKE 'true\\_%\\_%' ESCAPE '\\' "
            "OR message_id LIKE 'false\\_%\\_%' ESCAPE '\\'"
        )
        try:
            for row in smjid_cur.fetchall():
                if row[0]:
                    serialized_msg_jids.add(row[0])
        finally:
            smjid_cur.close()
        serialized_id_cache: dict[str, dict[str, tuple[str, str]]] = {}

        # 1. Insert LID mappings
        for lid, phone in lid_to_phone.items():
            conn.execute(
                "INSERT OR IGNORE INTO lid_mappings (lid_jid, phone_jid) VALUES (?, ?)",
                (lid, phone),
            )

        # 2. Insert contacts (defer when conversation scope restricts chats)
        scope_contacts = (
            request.source_kind != SOURCE_EXPORT_TXT
            and request.chat_scope != CHAT_SCOPE_ALL
        )
        filters_active = has_active_filters(request)
        expanded_selected = expand_selected_chat_jids(
            request.selected_chat_jids, existing_chats, lid_to_phone
        )
        now_iso = _utc_iso()

        def _insert_contacts(allowed_jids: set[str] | None) -> None:
            nonlocal added_contacts
            for contact in contacts:
                cjid = resolve_chat_jid(contact.jid, existing_chats, lid_to_phone, lid_index)
                if not cjid or cjid.endswith("@g.us"):
                    continue
                if allowed_jids is not None and cjid not in allowed_jids:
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

        if not scope_contacts:
            _insert_contacts(None)

        # Track metadata per chat for creating missing chat rows
        chat_meta: dict[str, dict] = {}
        for chat in chats:
            cjid = resolve_chat_jid(chat.jid, existing_chats, lid_to_phone, lid_index)
            if cjid:
                chat_meta[cjid] = {
                    "name": chat.name,
                    "push_name": chat.push_name,
                    "is_group": chat.is_group or cjid.endswith("@g.us"),
                    "archived": chat.archived,
                }

        latest_msg_by_chat: dict[str, tuple[int, dict]] = {}
        matched_chats: set[str] = set()
        source_msg_count = 0
        source_earliest = iter_source_earliest
        source_latest = iter_source_latest
        period_matched_count = 0
        matched_messages = 0
        processed = 0
        emit_progress = _make_progress_emitter(progress_cb)
        if emit_progress is not None:
            emit_progress(0, total_messages, 0, 0)

        for item in messages_iter:
            if processed > 0 and processed % 2000 == 0:
                time.sleep(0)
            if cancel_check is not None and cancel_check():
                raise LocalImportError("cancelled")

            resolved_chat = resolve_chat_jid(item.chat_jid, existing_chats, lid_to_phone, lid_index)
            if not resolved_chat or not item.msg_id:
                processed += 1
                continue

            ts_raw = normalize_timestamp(item.timestamp)
            source_msg_count += 1
            if ts_raw > 0:
                source_earliest = ts_raw if source_earliest == 0 else min(source_earliest, ts_raw)
                source_latest = max(source_latest, ts_raw)

            if not message_matches_period(ts_raw, request.date_from_ts, request.date_to_ts):
                processed += 1
                if emit_progress is not None and processed % progress_step == 0:
                    emit_progress(processed, total_messages, copied_media, matched_messages)
                continue
            period_matched_count += 1

            is_group_flag = bool(
                item.is_group
                or chat_meta.get(resolved_chat, {}).get("is_group", False)
                or resolved_chat.endswith("@g.us")
            )
            if not chat_matches_scope(
                resolved_chat, is_group_flag, request.chat_scope, expanded_selected, request.source_kind
            ):
                processed += 1
                if emit_progress is not None and processed % progress_step == 0:
                    emit_progress(processed, total_messages, copied_media, matched_messages)
                continue

            matched_messages += 1
            matched_chats.add(resolved_chat)
            storage_chat = resolve_storage_jid(
                resolved_chat, existing_chats, existing_msg_jids, lid_to_phone, lid_index
            )

            resolved_part = ""
            if item.participant_jid:
                resolved_part = resolve_chat_jid(item.participant_jid, existing_chats, lid_to_phone, lid_index)

            if resolved_chat not in chat_meta:
                chat_meta[resolved_chat] = {
                    "name": item.chat_name,
                    "push_name": "",
                    "is_group": is_group_flag,
                    "archived": False,
                }
            chat_meta.setdefault(storage_chat, chat_meta[resolved_chat])

            cache_key = (storage_chat, resolved_chat)
            aliases = alias_cache.get(cache_key)
            if aliases is None:
                merged_aliases = set(chat_aliases(storage_chat, lid_to_phone, lid_index) or {storage_chat})
                if resolved_chat != storage_chat:
                    merged_aliases.update(chat_aliases(resolved_chat, lid_to_phone, lid_index) or {resolved_chat})
                aliases = alias_cache[cache_key] = tuple(merged_aliases)
            marks = ",".join("?" * len(aliases))
            existing_row = conn.execute(
                f"SELECT message_id, message_type FROM messages WHERE message_id = ? AND remote_jid IN ({marks}) LIMIT 1",
                (item.msg_id, *aliases),
            ).fetchone()
            if not existing_row and serialized_msg_jids:
                norm_id = stored_id(item.msg_id)
                if norm_id:
                    for alias in aliases:
                        if alias not in serialized_msg_jids:
                            continue
                        chat_map = serialized_id_cache.get(alias)
                        if chat_map is None:
                            chat_map = {}
                            scur = conn.execute(
                                "SELECT message_id, message_type FROM messages "
                                "WHERE remote_jid = ? "
                                "AND (message_id LIKE 'true\\_%\\_%' ESCAPE '\\' "
                                "OR message_id LIKE 'false\\_%\\_%' ESCAPE '\\')",
                                (alias,),
                            )
                            try:
                                for mid, mtype_row in scur.fetchall():
                                    sid = stored_id(mid)
                                    if sid and sid not in chat_map:
                                        chat_map[sid] = (str(mid), str(mtype_row or ""))
                            finally:
                                scur.close()
                            serialized_id_cache[alias] = chat_map
                        hit = chat_map.get(norm_id)
                        if hit is not None:
                            existing_row = hit
                            break
            if existing_row:
                # The message stays as it is; only a missing attachment is restored.
                skipped_messages += 1
                if (
                    item.media is not None
                    and item.media.kind in allowed_media
                    and media_matches_direction(item.from_me, request.media_direction)
                ):
                    stored_msg_id = str(existing_row[0] or item.msg_id)
                    existing_type = str(existing_row[1] or "")
                    if item.media.kind == MEDIA_KIND_AUDIO or existing_type in ("audioMessage", "ptt", "audio"):
                        media_mtype = "audioMessage"
                    else:
                        media_mtype = existing_type or build_canonical_message(
                            item, storage_chat, resolved_part
                        )["messageType"]
                    copied, skipped = _store_imported_media(
                        own_dir, key, cleaned_index, stored_msg_id, media_mtype,
                        item.media.loader, created_media,
                    )
                    copied_media += copied
                    skipped_media += skipped
                processed += 1
                if emit_progress is not None and processed % progress_step == 0:
                    emit_progress(processed, total_messages, copied_media, matched_messages)
                continue

            canonical = build_canonical_message(item, storage_chat, resolved_part)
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
                    (item.msg_id, storage_chat, from_me, resolved_part, mtype, msg_json, ts, status, starred),
                )
            else:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO messages "
                    "(message_id, remote_jid, from_me, participant, message_type, message_json, timestamp, status) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (item.msg_id, storage_chat, from_me, resolved_part, mtype, msg_json, ts, status),
                )

            if cur.rowcount > 0:
                added_messages += 1
                existing_msg_jids.add(storage_chat)
                inserted_messages.append([item.msg_id, storage_chat])
                prev = latest_msg_by_chat.get(storage_chat)
                if prev is None or ts >= prev[0]:
                    latest_msg_by_chat[storage_chat] = (ts, canonical)

                if (
                    item.media is not None
                    and item.media.kind in allowed_media
                    and media_matches_direction(item.from_me, request.media_direction)
                ):
                    copied, skipped = _store_imported_media(
                        own_dir, key, cleaned_index, item.msg_id, mtype,
                        item.media.loader, created_media,
                    )
                    copied_media += copied
                    skipped_media += skipped
            else:
                skipped_messages += 1

            processed += 1
            if emit_progress is not None and processed % progress_step == 0:
                emit_progress(processed, total_messages, copied_media, matched_messages)

        if iter_source_count > source_msg_count:
            source_msg_count = iter_source_count
        if period_matched_count == 0 and iter_period_has_matches is True:
            period_matched_count = 1

        if matched_messages == 0 and filters_active:
            _raise_empty_selection_error(
                request, source_msg_count, period_matched_count, source_earliest, source_latest
            )

        if scope_contacts:
            _insert_contacts(matched_chats)

        # 3. Insert missing chat rows (and never touch unread_count or existing rows)
        for cjid, (last_ts, last_msg) in latest_msg_by_chat.items():
            meta = chat_meta.get(cjid, {})
            is_group = bool(meta.get("is_group", cjid.endswith("@g.us")))
            chat_type = "group" if is_group else "chat"
            last_enc = _encrypt_json_str(fernet, last_msg)
            existing_alias = (
                cjid
                if cjid in existing_chats
                else next((a for a in chat_aliases(cjid, lid_to_phone, lid_index) if a in existing_chats), "")
            )
            if not existing_alias:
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
                    (last_enc, last_ts, now_iso, existing_alias),
                )
                if cur.rowcount > 0:
                    revived_chats.append(existing_alias)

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
        backup_path,
        inserted_messages,
        inserted_contacts,
        inserted_chats,
        revived_chats,
        own_dir=own_dir,
        created_media=created_media,
    )
    prune_old_safety_backups(own_dir, MAX_SAFETY_BACKUPS, keep_filename=backup_name)

    if emit_progress is not None:
        final_total = max(total_messages, added_messages + skipped_messages)
        emit_progress(final_total, final_total, copied_media, matched_messages)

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
    key: bytes,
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
    encrypted = encrypt(raw, key)      # a large file without holding the window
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
    *,
    own_dir: str = "",
    created_media: list[str] | None = None,
) -> None:
    """Record what an import added so undo can remove only that."""
    path = _manifest_path(backup_path)
    media_rels: list[str] = []
    if own_dir and created_media:
        own_real = os.path.realpath(own_dir)
        for item_path in created_media:
            try:
                rel = os.path.relpath(os.path.realpath(item_path), own_real).replace("\\", "/")
            except ValueError:
                continue
            if rel.startswith(("media/", "voice_messages/")) and ".." not in rel.split("/"):
                media_rels.append(rel)
    try:
        with open(path + ".tmp", "w", encoding="utf-8") as stream:
            json.dump(
                {
                    "messages": messages,
                    "contacts": contacts,
                    "chats": chats,
                    "revived": revived,
                    "media": media_rels,
                },
                stream,
            )
        os.replace(path + ".tmp", path)
    except OSError:
        logging.warning("[local-import] Could not write the import manifest")
        _safe_unlink(path + ".tmp")


def _cleanup_manifest_media(
    own_dir: str,
    media_rels: list[str],
    progress_cb: Callable[[int], None] | None = None,
) -> None:
    if not own_dir or not media_rels:
        if progress_cb is not None:
            progress_cb(98)
        return
    allowed_roots = (
        os.path.realpath(os.path.join(own_dir, "media")),
        os.path.realpath(os.path.join(own_dir, "voice_messages")),
    )
    total = len(media_rels)
    step = max(1, min(250, total // 40))
    for idx, rel in enumerate(media_rels, 1):
        cleaned = str(rel or "").replace("\\", "/").lstrip("/")
        if not cleaned or ".." in cleaned.split("/"):
            continue
        candidate = os.path.realpath(os.path.join(own_dir, cleaned))
        in_allowed = False
        for root in allowed_roots:
            try:
                if os.path.commonpath([root, candidate]) == root and candidate != root:
                    in_allowed = True
                    break
            except ValueError:
                continue
        if in_allowed:
            _safe_unlink(candidate)
        if idx % 500 == 0:
            time.sleep(0)
        if progress_cb is not None and (idx % step == 0 or idx == total):
            progress_cb(50 + int(idx * 48 / total))


def _undo_from_manifest(
    own_db: str,
    manifest_path: str,
    progress_cb: Callable[[int], None] | None = None,
) -> bool:
    """Delete only the rows and media the import added; False if unusable."""
    try:
        with open(manifest_path, encoding="utf-8") as stream:
            data = json.load(stream)
        messages = [(str(m[0]), str(m[1])) for m in data["messages"]]
        contacts = [str(c) for c in data["contacts"]]
        chats = [str(c) for c in data["chats"]]
        revived = [str(c) for c in data.get("revived", [])]
        media_rels = [str(p) for p in data.get("media", []) if isinstance(p, str)]
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return False
    if progress_cb is not None:
        progress_cb(18)
    conn = sqlite3.connect(own_db, timeout=15, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        total_msgs = len(messages)
        if total_msgs:
            chunk_size = 5000
            for start in range(0, total_msgs, chunk_size):
                batch = messages[start:start + chunk_size]
                conn.executemany(
                    "DELETE FROM messages WHERE message_id = ? AND remote_jid = ?",
                    batch,
                )
                if start + chunk_size < total_msgs:
                    time.sleep(0)
                if progress_cb is not None:
                    done = min(total_msgs, start + len(batch))
                    progress_cb(18 + int(done * 26 / total_msgs))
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
    if progress_cb is not None:
        progress_cb(50)
    _cleanup_manifest_media(os.path.dirname(own_db), media_rels, progress_cb=progress_cb)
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
    try:
        with open(tmp, "wb") as stream:
            stream.write(token)
        os.replace(tmp, path)
    except Exception:
        _safe_unlink(tmp)
        raise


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
        if not isinstance(data, dict):
            return None
        known_fields = {f.name for f in dataclasses.fields(ImportRequest)}
        data = {k: v for k, v in data.items() if k in known_fields}
        if "media_kinds" in data:
            raw_kinds = data["media_kinds"]
            data["media_kinds"] = tuple(raw_kinds) if isinstance(raw_kinds, list) else ALL_MEDIA_KINDS
        if "selected_chat_jids" in data:
            raw_jids = data["selected_chat_jids"]
            data["selected_chat_jids"] = (
                tuple(str(j) for j in raw_jids if j) if isinstance(raw_jids, (list, tuple)) else ()
            )
        if data.get("chat_scope") not in ALL_CHAT_SCOPES:
            data["chat_scope"] = CHAT_SCOPE_ALL
        if data.get("media_direction") not in ALL_MEDIA_DIRECTIONS:
            data["media_direction"] = MEDIA_DIRECTION_ALL
        for ts_field in ("date_from_ts", "date_to_ts"):
            if ts_field in data:
                try:
                    data[ts_field] = max(0, int(data[ts_field] or 0))
                except (TypeError, ValueError):
                    data[ts_field] = 0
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
    entries: list[tuple[SafetyBackupInfo, int]] = []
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
        entries.append((
            SafetyBackupInfo(
                path=full,
                filename=name,
                created_ts=created_ts,
                size_bytes=int(st.st_size),
            ),
            int(st.st_mtime_ns),
        ))
    entries.sort(key=lambda pair: (pair[0].created_ts, pair[1], pair[0].filename), reverse=True)
    return [pair[0] for pair in entries]


def prune_old_safety_backups(
    own_dir: str,
    keep: int = MAX_SAFETY_BACKUPS,
    *,
    keep_filename: str = "",
) -> int:
    """Remove oldest safety backups beyond *keep*, always preserving *keep_filename*."""
    if keep < 0:
        keep = 0
    backups = list_safety_backups(own_dir)
    if keep_filename:
        backups.sort(key=lambda b: 0 if b.filename == keep_filename else 1)
    removed = 0
    for item in backups[keep:]:
        _safe_unlink(item.path)
        _safe_unlink(_manifest_path(item.path))
        removed += 1
        logging.info("[local-import] pruned old safety backup %s", item.filename)
    return removed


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
    try:
        with open(tmp, "w", encoding="utf-8") as stream:
            json.dump({"backup_filename": backup_filename}, stream)
        os.replace(tmp, path)
    except Exception:
        _safe_unlink(tmp)
        raise


def has_pending_undo(own_dir: str) -> bool:
    return os.path.isfile(os.path.join(own_dir, PENDING_UNDO_FILE))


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


def undo_import_from_backup(
    own_dir: str,
    backup_filename: str,
    progress_cb: Callable[[int], None] | None = None,
) -> None:
    """Restore ``messages.db`` from *backup_filename* after verifying integrity."""
    if progress_cb is not None:
        progress_cb(0)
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
    if progress_cb is not None:
        progress_cb(10)

    own_db = os.path.join(own_dir, DB_NAME)
    manifest = _manifest_path(backup_path)
    # Prefer removing only what the import added, so messages received since
    # then survive; fall back to the full restore for older backups.
    if (
        os.path.isfile(manifest)
        and os.path.isfile(own_db)
        and _undo_from_manifest(own_db, manifest, progress_cb=progress_cb)
    ):
        _safe_unlink(manifest)
        _safe_unlink(backup_path)
        if progress_cb is not None:
            progress_cb(100)
        logging.info("[local-import] removed imported rows (%s)", backup_filename)
        return
    if progress_cb is not None:
        progress_cb(20)
    tmp_db = own_db + ".restore.tmp"
    try:
        _backup_sqlite_db(backup_path, tmp_db)
        if progress_cb is not None:
            progress_cb(85)
        for suffix in ("-wal", "-shm"):
            _safe_unlink(own_db + suffix)
        os.replace(tmp_db, own_db)
    except Exception:
        _safe_unlink(tmp_db)
        raise
    _safe_unlink(backup_path)
    if progress_cb is not None:
        progress_cb(100)
    logging.info("[local-import] restored database from %s", backup_filename)
