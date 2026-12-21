"""Pure formatting, validation, and error-mapping helpers for local import UI."""

from __future__ import annotations

import datetime
import os

from core.local_history_import.filters import (
    date_format_example,
    format_local_date_only,
    resolve_period_bounds,
)
from core.local_history_import.jid_normalize import normalize_jid
from core.locale_format import get_datetime_format
from core.local_history_import.models import (
    ALL_CHAT_SCOPES,
    ALL_MEDIA_DIRECTIONS,
    CHAT_SCOPE_ALL,
    CHAT_SCOPE_SELECTED,
    DiscoveredIosBackup,
    ImportPreview,
    ImportRequest,
    LocalImportError,
    MEDIA_DIRECTION_ALL,
    PERIOD_ALL,
    SafetyBackupInfo,
    SOURCE_ANDROID_BACKUP,
    SOURCE_EXPORT_TXT,
    SOURCE_IOS_BACKUP,
    SOURCE_IOS_FOLDER,
    SourceChatSummary,
)

_HINT_KEYS = {
    SOURCE_IOS_BACKUP: "local_import_hint_ios_backup",
    SOURCE_IOS_FOLDER: "local_import_hint_ios_folder",
    SOURCE_ANDROID_BACKUP: "local_import_hint_android",
    SOURCE_EXPORT_TXT: "local_import_hint_txt",
}

_ERROR_KEYS = {
    "source_not_found": "local_import_err_source_not_found",
    "password_required": "local_import_err_password_required",
    "wrong_password": "local_import_err_wrong_password",
    "key_required": "local_import_err_key_required",
    "invalid_key": "local_import_err_invalid_key",
    "e2ee_excluded": "local_import_err_e2ee_excluded",
    "unsupported_format": "local_import_err_unsupported_format",
    "corrupt_source": "local_import_err_corrupt_source",
    "no_messages": "local_import_err_no_messages",
    "no_messages_in_period": "local_import_err_no_messages_in_period",
    "no_messages_for_filters": "local_import_err_no_messages_for_filters",
    "custom_dates_required": "local_import_err_custom_dates_required",
    "invalid_date": "local_import_err_invalid_date",
    "date_range_inverted": "local_import_err_date_range_inverted",
    "no_chats_selected": "local_import_err_no_chats_selected",
    "no_own_database": "local_import_err_no_own_database",
    "target_chat_required": "local_import_err_target_chat_required",
    "own_name_required_for_direction": "local_import_err_own_name_required_for_direction",
    "cancelled": "local_import_cancelled",
    "backup_not_found": "local_import_err_backup_not_found",
    "backup_corrupt": "local_import_err_backup_corrupt",
    "no_space": "local_import_err_no_space",
}


def source_hint_key(source_kind: str) -> str:
    """Return the i18n key for the contextual guidance of *source_kind*."""
    return _HINT_KEYS.get(source_kind, "local_import_hint_ios_backup")


def secret_label_key(source_kind: str) -> str:
    """Return the source-specific label key for the password/key field."""
    if source_kind == SOURCE_ANDROID_BACKUP:
        return "local_import_android_key_label"
    return "local_import_ios_password_label"


def should_show_secret_field(
    source_kind: str,
    source_path: str,
    discovered_backups,
) -> bool:
    """Whether the password/key field applies to the current source & path."""
    if source_kind == SOURCE_ANDROID_BACKUP:
        return True
    if source_kind != SOURCE_IOS_BACKUP:
        return False
    cleaned = (source_path or "").strip()
    if cleaned and discovered_backups:
        target = os.path.normcase(os.path.abspath(cleaned))
        for item in discovered_backups:
            if os.path.normcase(os.path.abspath(item.path)) == target:
                return bool(item.encrypted)
    return True


def error_message_key(code: str) -> str:
    """Map a ``LocalImportError.code`` to a user-facing i18n key."""
    return _ERROR_KEYS.get(code, "local_import_err_generic")


def format_import_error(err: LocalImportError, t, date_fmt: str | None = None) -> str:
    """Format *err* including the source date range when available."""
    if err.code in ("no_messages_in_period", "no_messages_for_filters"):
        if err.earliest_ts > 0 and err.latest_ts > 0:
            earliest = format_local_date_only(err.earliest_ts, t=t, date_fmt=date_fmt)
            latest = format_local_date_only(err.latest_ts, t=t, date_fmt=date_fmt)
            if earliest and latest:
                key = (
                    "local_import_err_no_messages_in_period_range"
                    if err.code == "no_messages_in_period"
                    else "local_import_err_no_messages_for_filters_range"
                )
                return t(key).format(earliest=earliest, latest=latest)
    return t(error_message_key(err.code))


def format_validation_error(err_key: str, t, date_fmt: str | None = None) -> str:
    """Format a validation error key, filling ``{example}`` for invalid dates."""
    if err_key == "local_import_err_invalid_date":
        return t(err_key).format(example=date_format_example(t=t, date_fmt=date_fmt))
    return t(err_key)


def format_pick_chats_button_label(selected_count: int, t) -> str:
    """Return the accessible button label including the active selection count."""
    count = max(0, int(selected_count or 0))
    if count == 0:
        return t("local_import_pick_chats_button_none")
    return t("local_import_pick_chats_button_count").format(count=count)


def fallback_chat_label(jid: str, t) -> str:
    """Label for a chat that has no name: its phone number, or a generic label.

    Never the bare user part of a group or ``@lid`` JID: it reads like a
    phone number to a screen-reader user, and it is not one.
    """
    user, _, domain = normalize_jid(jid or "").partition("@")
    if domain == "s.whatsapp.net" and user.isdigit():
        return f"+{user}"
    if domain == "g.us":
        return t("unknown_group")
    return t("unknown_contact")


def format_source_chat_label(chat: SourceChatSummary, t, date_fmt: str | None = None) -> str:
    """Format one backup conversation row for the accessible picker list."""
    date_str = format_local_date_only(chat.last_ts, t=t, date_fmt=date_fmt) or "-"
    name = chat.display_name or fallback_chat_label(chat.jid, t)
    if chat.is_group:
        return t("local_import_chats_item_group").format(
            name=name,
            group=t("local_import_chats_group_tag"),
            count=chat.message_count,
            date=date_str,
        )
    return t("local_import_chats_item").format(
        name=name,
        count=chat.message_count,
        date=date_str,
    )


def format_size_mb(size_bytes: int) -> str:
    """Format *size_bytes* as a human-readable megabyte string."""
    mb = max(0.0, float(size_bytes) / (1024.0 * 1024.0))
    return f"{mb:.1f} MB"


def format_size_human(size_bytes: int) -> str:
    """Format *size_bytes* as MB below 1024 MB and GB at or above 1024 MB."""
    mb = max(0.0, float(size_bytes) / (1024.0 * 1024.0))
    if mb >= 1024.0:
        gb = mb / 1024.0
        return f"{gb:.2f} GB"
    return f"{mb:.1f} MB"


def format_import_progress(
    processed: int,
    total: int,
    copied_media: int,
    include_media: bool,
    t,
    *,
    filtered: bool = False,
    matched: int = 0,
) -> tuple[str, int]:
    """Return ``(status_text, percent_or_minus_one)`` for the startup import dialog."""
    if total > 0:
        percent = max(0, min(100, int(processed * 100 // total)))
        if filtered:
            if include_media:
                text = t("local_import_progress_filtered_media").format(
                    percent=percent,
                    matched=matched,
                    media=copied_media,
                )
            else:
                text = t("local_import_progress_filtered").format(
                    percent=percent,
                    matched=matched,
                )
        elif include_media:
            text = t("local_import_progress_detail_media").format(
                processed=processed,
                total=total,
                percent=percent,
                media=copied_media,
            )
        else:
            text = t("local_import_progress_detail").format(
                processed=processed,
                total=total,
                percent=percent,
            )
        return text, percent
    return t("local_import_progress_count").format(count=processed), -1


def _format_local_date(ts: int, t=None) -> str:
    if not ts:
        return ""
    fallback = "%d/%m/%Y %H:%M"
    if callable(t):
        try:
            cand = t("datetime_fmt")
        except KeyError:
            cand = None
        if isinstance(cand, str) and "%" in cand:
            fallback = cand
    fmt = get_datetime_format(fallback)
    try:
        return datetime.datetime.fromtimestamp(int(ts)).strftime(fmt)
    except (OSError, OverflowError, ValueError):
        return ""


def format_backup_label(info: SafetyBackupInfo, t) -> str:
    """Format a pre-import safety backup entry for the dropdown."""
    date_str = _format_local_date(info.created_ts, t) or info.filename
    return t("local_import_backup_item").format(
        date=date_str,
        size=format_size_mb(info.size_bytes),
    )


def format_ios_backup_label(info: DiscoveredIosBackup, t) -> str:
    """Format a discovered Windows iPhone backup for the dropdown."""
    date_str = _format_local_date(info.last_backup_ts, t)
    enc_label = t("local_import_ios_encrypted_tag") if info.encrypted else t("local_import_ios_open_tag")
    return t("local_import_ios_backup_item").format(
        device=info.device_name,
        date=date_str or "-",
        status=enc_label,
    )


def format_preview_summary(preview: ImportPreview, t) -> str:
    """Format a read-only ``ImportPreview`` into an accessible summary."""
    earliest = _format_local_date(preview.earliest_ts, t) or "-"
    latest = _format_local_date(preview.latest_ts, t) or "-"
    lines = [
        t("local_import_preview_text").format(
            chats=preview.chat_count,
            messages=preview.message_count,
            media=preview.media_count,
            earliest=earliest,
            latest=latest,
        )
    ]
    if preview.estimated_bytes > 0 and preview.available_bytes >= 0:
        lines.append(
            t("local_import_preview_space").format(
                needed=format_size_human(preview.estimated_bytes),
                free=format_size_human(preview.available_bytes),
            )
        )
        if preview.estimated_bytes > preview.available_bytes or "low_disk_space" in preview.warnings:
            lines.append(t("local_import_preview_low_space"))
    return "\n".join(lines)


def chat_choices_from_window(
    main_window, names: dict[str, str] | None = None
) -> list[tuple[str, str]]:
    """Return ``[(jid, label)]`` sorted by label, never exposing raw JIDs.

    A chat without a name is labelled by :func:`fallback_chat_label`. Pass
    *names* when :func:`chat_names_from_window` was already called.
    """
    if names is None:
        names = chat_names_from_window(main_window)
    i18n = getattr(main_window, "i18n", None)
    t = getattr(i18n, "t", None) or (lambda key: key)
    items = [(jid, name or fallback_chat_label(jid, t)) for jid, name in names.items()]
    items.sort(key=lambda pair: pair[1].casefold())
    return items


def chat_names_from_window(main_window) -> dict[str, str]:
    """Return ``{jid: name}`` for the account's chats; ``""`` when unnamed.

    Only real names: these also seed the names of the backup's chats, where
    a placeholder would hide the name the backup itself has.
    """
    chats = getattr(main_window, "chats", None)
    if not isinstance(chats, dict):
        return {}
    contacts = getattr(main_window, "contacts", None)
    if not isinstance(contacts, dict):
        contacts = {}

    resolver = getattr(main_window, "get_display_name", None)
    i18n = getattr(main_window, "i18n", None)
    t = getattr(i18n, "t", None)
    # The window's own placeholders for unnamed chats are not names.
    placeholders = (
        {t("unknown_contact"), t("unknown_group"), t("unnamed_participant")} if callable(t) else set()
    )
    names: dict[str, str] = {}
    for raw_jid, chat in chats.items():
        jid = normalize_jid(str(raw_jid or ""))
        if not jid or not isinstance(chat, dict):
            continue
        name = ""
        if callable(resolver):
            try:
                name = str(resolver(jid) or "").strip()
            except Exception:
                name = ""
        if not name:
            contact = contacts.get(jid) if isinstance(contacts.get(jid), dict) else {}
            name = str(
                chat.get("name")
                or chat.get("pushName")
                or contact.get("name")
                or contact.get("pushName")
                or ""
            ).strip()
        if "@" in name or name in placeholders:
            name = ""
        names[jid] = name
    return names


def validate_dialog_inputs(
    source_kind: str,
    source_path: str,
    secret: str,
    target_chat_jid: str,
) -> str | None:
    """Validate user inputs before running a preview or queuing an import."""
    path = (source_path or "").strip()
    if not path:
        return "local_import_err_source_not_found"

    if source_kind == SOURCE_IOS_BACKUP:
        if not os.path.isdir(path):
            return "local_import_err_source_not_found"
    elif source_kind == SOURCE_IOS_FOLDER:
        if not os.path.exists(path):
            return "local_import_err_source_not_found"
    elif source_kind == SOURCE_ANDROID_BACKUP:
        if not os.path.isfile(path):
            return "local_import_err_source_not_found"
        if path.lower().endswith(".crypt15") and not (secret or "").strip():
            return "local_import_err_key_required"
    elif source_kind == SOURCE_EXPORT_TXT:
        if not os.path.isfile(path):
            return "local_import_err_source_not_found"
        if not normalize_jid(target_chat_jid or ""):
            return "local_import_err_target_chat_required"
    else:
        return "local_import_err_unsupported_format"

    return None


def validate_source_for_chat_list(
    source_kind: str,
    source_path: str,
    secret: str,
) -> str | None:
    """Validate source path and required key before scanning chats from a backup."""
    path = (source_path or "").strip()
    if not path:
        return "local_import_err_source_not_found"
    if source_kind == SOURCE_IOS_BACKUP:
        if not os.path.isdir(path):
            return "local_import_err_source_not_found"
    elif source_kind == SOURCE_IOS_FOLDER:
        if not os.path.exists(path):
            return "local_import_err_source_not_found"
    elif source_kind == SOURCE_ANDROID_BACKUP:
        if not os.path.isfile(path):
            return "local_import_err_source_not_found"
        if path.lower().endswith(".crypt15") and not (secret or "").strip():
            return "local_import_err_key_required"
    else:
        return "local_import_err_unsupported_format"
    return None


def build_import_request(
    kind: str,
    path: str,
    secret: str,
    media_dir: str,
    chat_choice: tuple[str, str] | None,
    include_media: bool,
    checked_media_kinds,
    own_sender_name: str,
    period_preset: str = PERIOD_ALL,
    date_from_text: str = "",
    date_to_text: str = "",
    chat_scope: str = CHAT_SCOPE_ALL,
    selected_chat_jids=(),
    media_direction: str = MEDIA_DIRECTION_ALL,
    *,
    now: datetime.datetime | None = None,
    date_fmt: str | None = None,
    t=None,
):
    """Turn the dialog's field values into ``(ImportRequest | None, error_key | None)``.

    *secret* is used only when the chosen source needs one (the caller decides);
    *chat_choice* is the ``(jid, name)`` picked for an exported chat, if any.
    """
    path = (path or "").strip()
    target_jid, target_name = chat_choice if (kind == SOURCE_EXPORT_TXT and chat_choice) else ("", "")
    err = validate_dialog_inputs(kind, path, secret, target_jid)
    if err:
        return None, err

    from_ts, to_ts, period_err = resolve_period_bounds(
        period_preset,
        date_from_text,
        date_to_text,
        now=now,
        date_fmt=date_fmt,
        t=t,
    )
    if period_err:
        return None, period_err

    effective_scope = CHAT_SCOPE_ALL if kind == SOURCE_EXPORT_TXT else (chat_scope or CHAT_SCOPE_ALL)
    if effective_scope not in ALL_CHAT_SCOPES:
        effective_scope = CHAT_SCOPE_ALL

    cleaned_jids: tuple[str, ...] = ()
    if effective_scope == CHAT_SCOPE_SELECTED:
        cleaned_jids = tuple(
            dict.fromkeys(str(j).strip() for j in (selected_chat_jids or ()) if str(j).strip())
        )
        if not cleaned_jids:
            return None, "local_import_err_no_chats_selected"

    selected = tuple(checked_media_kinds) if include_media else ()
    effective_direction = (
        media_direction
        if (include_media and selected and media_direction in ALL_MEDIA_DIRECTIONS)
        else MEDIA_DIRECTION_ALL
    )
    cleaned_own_name = (own_sender_name or "").strip()
    if (
        kind == SOURCE_EXPORT_TXT
        and include_media
        and bool(selected)
        and effective_direction != MEDIA_DIRECTION_ALL
        and not cleaned_own_name
    ):
        return None, "local_import_err_own_name_required_for_direction"
    return ImportRequest(
        source_kind=kind,
        source_path=path,
        include_media=include_media and bool(selected),
        media_kinds=selected,
        media_direction=effective_direction,
        secret=secret,
        media_dir=(media_dir or "").strip(),
        target_chat_jid=target_jid,
        target_chat_name=target_name,
        own_sender_name=cleaned_own_name,
        date_from_ts=from_ts,
        date_to_ts=to_ts,
        chat_scope=effective_scope,
        selected_chat_jids=cleaned_jids,
    ), None
