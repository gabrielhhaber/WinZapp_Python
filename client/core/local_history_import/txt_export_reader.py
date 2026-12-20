"""Reader for WhatsApp official chat exports (``.txt`` or ``.zip``)."""

from __future__ import annotations

import os
import re
import zipfile
from datetime import datetime
from typing import Callable, Iterable

from core.local_history_import.jid_normalize import (
    clean_imported_name,
    deterministic_message_id,
    normalize_jid,
)
from core.local_history_import.models import (
    CountedIterable,
    ImportedChat,
    ImportedMediaRef,
    ImportedMessage,
    LocalImportError,
)

# iOS export: [12/05/2024, 14:30:05] Sender: Text
_IOS_LINE_RE = re.compile(
    r"^[\u200e\u200f\ufeff]*\[(\d{1,2}[./-]\d{1,2}[./-]\d{2,4}),?\s+"
    r"(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[APap]\.?[Mm]\.?)?)\]\s+([^:]+?):\s(.*)$"
)
# Android export: 12/05/2024, 14:30 - Sender: Text  (or without comma)
_ANDROID_LINE_RE = re.compile(
    r"^[\u200e\u200f\ufeff]*(\d{1,2}[./-]\d{1,2}[./-]\d{2,4}),?\s+"
    r"(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[APap]\.?[Mm]\.?)?)\s+[-\u2013]\s+([^:]+?):\s(.*)$"
)
# Timestamped system notice without "Sender: "
_SYSTEM_LINE_RE = re.compile(
    r"^[\u200e\u200f\ufeff]*(?:\[\d{1,2}[./-]\d{1,2}[./-]\d{2,4},?\s+\d{1,2}:\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4},?\s+\d{1,2}:\d{2})"
)

_ATTACH_RE = re.compile(
    r"(?:<\s*(?:attached|anexado|adjunto|allegato|załączono|eklendi|atașat|مرفق)\s*:\s*([^>]+)>|"
    r"([^\s<>\"']+?\.[a-zA-Z0-9]{2,5})\s*\((?:file attached|arquivo anexado|archivo adjunto|plik załączony|file allegato|dosya eklendi|fișier atașat)\))",
    re.IGNORECASE,
)

_EXT_TYPES = {
    ".jpg": ("imageMessage", "image", "image/jpeg"),
    ".jpeg": ("imageMessage", "image", "image/jpeg"),
    ".png": ("imageMessage", "image", "image/png"),
    ".gif": ("videoMessage", "video", "video/mp4"),
    ".mp4": ("videoMessage", "video", "video/mp4"),
    ".mov": ("videoMessage", "video", "video/mp4"),
    ".3gp": ("videoMessage", "video", "video/3gpp"),
    ".opus": ("audioMessage", "audio", "audio/ogg; codecs=opus"),
    ".ogg": ("audioMessage", "audio", "audio/ogg; codecs=opus"),
    ".mp3": ("audioMessage", "audio", "audio/mpeg"),
    ".m4a": ("audioMessage", "audio", "audio/mp4"),
    ".wav": ("audioMessage", "audio", "audio/wav"),
    ".aac": ("audioMessage", "audio", "audio/aac"),
    ".webp": ("stickerMessage", "sticker", "image/webp"),
}


def _detect_dmy(date_samples: list[str]) -> bool:
    """Return True if dates are DD/MM/YYYY, False if MM/DD/YYYY."""
    for sample in date_samples:
        parts = re.split(r"[./-]", sample)
        if len(parts) != 3:
            continue
        first, second = int(parts[0]), int(parts[1])
        if first > 12:
            return True
        if second > 12:
            return False
    return True


def _parse_timestamp(date_str: str, time_str: str, dmy: bool) -> int:
    parts = re.split(r"[./-]", date_str)
    if len(parts) != 3:
        return 0
    a, b, y = int(parts[0]), int(parts[1]), int(parts[2])
    if y < 100:
        y += 2000
    day, month = (a, b) if dmy else (b, a)

    t_clean = time_str.strip().replace(".", "").upper()
    ampm = ""
    if t_clean.endswith("AM") or t_clean.endswith("PM"):
        ampm = t_clean[-2:]
        t_clean = t_clean[:-2].strip()
    tparts = t_clean.split(":")
    hour = int(tparts[0])
    minute = int(tparts[1]) if len(tparts) > 1 else 0
    second = int(tparts[2]) if len(tparts) > 2 else 0
    if ampm == "PM" and hour < 12:
        hour += 12
    elif ampm == "AM" and hour == 12:
        hour = 0
    try:
        return int(datetime(y, month, day, hour, minute, second).timestamp())
    except ValueError:
        return 0


def _media_for_attachment(
    filename: str,
    zip_handle: zipfile.ZipFile | None,
    zip_path: str,
    zip_names: dict[str, str],
    zip_sizes: dict[str, int],
    folder_dir: str,
) -> tuple[str, ImportedMediaRef]:
    clean_name = os.path.basename(filename.strip())
    ext = os.path.splitext(clean_name)[1].lower()
    mtype, kind, mime = _EXT_TYPES.get(ext, ("documentMessage", "document", ""))
    is_ptt = ext in (".opus", ".ogg") and "PTT" in clean_name.upper()
    is_gif = ext == ".gif"

    loader: Callable[[], bytes | None] | None = None
    file_size = 0
    if zip_handle is not None and clean_name.lower() in zip_names:
        member = zip_names[clean_name.lower()]
        file_size = zip_sizes.get(clean_name.lower(), 0)
        loader = (lambda zf=zip_handle, zp=zip_path, mem=member: _read_open_zip_member(zf, zp, mem))
    elif folder_dir:
        candidate = os.path.join(folder_dir, clean_name)
        if os.path.isfile(candidate):
            try:
                file_size = os.path.getsize(candidate)
            except OSError:
                file_size = 0
            loader = (lambda p=candidate: _read_disk(p))

    return mtype, ImportedMediaRef(
        kind=kind,
        mimetype=mime,
        filename=clean_name,
        file_size=file_size,
        is_ptt=is_ptt,
        is_gif=is_gif,
        source_path=clean_name,
        loader=loader,
    )


def _read_open_zip_member(
    zf: zipfile.ZipFile, zip_path: str, member: str
) -> bytes | None:
    try:
        if zf.fp is not None:
            return zf.read(member)
    except (OSError, zipfile.BadZipFile, KeyError, RuntimeError, ValueError):
        pass
    try:
        with zipfile.ZipFile(zip_path, "r") as reopened:
            return reopened.read(member)
    except (OSError, zipfile.BadZipFile, KeyError):
        return None


def _read_disk(path: str) -> bytes | None:
    try:
        with open(path, "rb") as stream:
            return stream.read()
    except OSError:
        return None


def open_txt_export_source(
    source_path: str,
    target_chat_jid: str,
    target_chat_name: str = "",
    own_sender_name: str = "",
):
    """Parse an official WhatsApp ``.txt`` or ``.zip`` export for *target_chat_jid*."""
    if not source_path or not os.path.isfile(source_path):
        raise LocalImportError("source_not_found")
    chat_jid = normalize_jid(target_chat_jid)
    if not chat_jid:
        raise LocalImportError("target_chat_required")

    zip_handle: zipfile.ZipFile | None = None
    zip_names: dict[str, str] = {}
    zip_sizes: dict[str, int] = {}
    folder_dir = ""
    raw_text = ""

    def _close_zip() -> None:
        if zip_handle is not None:
            try:
                zip_handle.close()
            except OSError:
                pass

    try:
        if source_path.lower().endswith(".zip"):
            try:
                zip_handle = zipfile.ZipFile(source_path, "r")
                txt_member = ""
                for info in zip_handle.infolist():
                    if info.is_dir():
                        continue
                    # Guard against zip traversal paths in member names.
                    norm = info.filename.replace("\\", "/")
                    if norm.startswith("/") or ".." in norm.split("/"):
                        continue
                    base = os.path.basename(norm)
                    if base:
                        zip_names[base.lower()] = info.filename
                        zip_sizes[base.lower()] = max(0, int(info.file_size or 0))
                    if base.lower() == "_chat.txt" or (not txt_member and base.lower().endswith(".txt")):
                        txt_member = info.filename
                if not txt_member:
                    raise LocalImportError("unsupported_format")
                raw_text = zip_handle.read(txt_member).decode("utf-8-sig", errors="replace")
            except zipfile.BadZipFile as exc:
                raise LocalImportError("corrupt_source") from exc
        else:
            folder_dir = os.path.dirname(source_path)
            try:
                with open(source_path, "r", encoding="utf-8-sig", errors="replace") as stream:
                    raw_text = stream.read()
            except OSError as exc:
                raise LocalImportError("source_not_found") from exc

        lines = raw_text.splitlines()
        date_samples: list[str] = []
        for line in lines:
            m = _IOS_LINE_RE.match(line) or _ANDROID_LINE_RE.match(line)
            if m:
                date_samples.append(m.group(1))
        if not date_samples:
            raise LocalImportError("unsupported_format")

        dmy = _detect_dmy(date_samples)
        own_folded = own_sender_name.strip().casefold()
        is_group = chat_jid.endswith("@g.us")
        clean_chat_name = clean_imported_name(target_chat_name, is_group=is_group)

        entries: list[tuple[int, str, str]] = []
        for line in lines:
            m = _IOS_LINE_RE.match(line) or _ANDROID_LINE_RE.match(line)
            if m:
                ts = _parse_timestamp(m.group(1), m.group(2), dmy)
                sender = m.group(3).strip()
                body = m.group(4)
                entries.append((ts, sender, body))
            elif entries and not _SYSTEM_LINE_RE.match(line):
                prev_ts, prev_sender, prev_body = entries[-1]
                entries[-1] = (prev_ts, prev_sender, prev_body + "\n" + line)

        seq_per_ts: dict[int, int] = {}
        messages: list[ImportedMessage] = []
        for ts, sender, body in entries:
            seq = seq_per_ts.get(ts, 0)
            seq_per_ts[ts] = seq + 1
            from_me = bool(own_folded and sender.casefold() == own_folded)
            participant = "" if from_me else ("" if is_group else chat_jid)

            clean_body = body.strip("\u200e\u200f ")
            att_match = _ATTACH_RE.search(clean_body)
            media_ref: ImportedMediaRef | None = None
            msg_type = "conversation"
            text = clean_body
            caption = ""
            if att_match:
                att_name = att_match.group(1) or att_match.group(2)
                msg_type, media_ref = _media_for_attachment(
                    att_name, zip_handle, source_path, zip_names, zip_sizes, folder_dir
                )
                text = ""
                caption = _ATTACH_RE.sub("", clean_body).strip()

            msg_id = deterministic_message_id(
                chat_jid, ts, from_me, sender, (text or caption or (media_ref.filename if media_ref else ""))[:80], seq=seq,
            )
            messages.append(ImportedMessage(
                chat_jid=chat_jid,
                chat_name=clean_chat_name,
                is_group=is_group,
                msg_id=msg_id,
                from_me=from_me,
                participant_jid=participant,
                participant_name="" if from_me else clean_imported_name(sender),
                timestamp=ts,
                message_type=msg_type,
                text=text,
                caption=caption,
                media=media_ref,
            ))

        chat = ImportedChat(jid=chat_jid, name=clean_chat_name, is_group=is_group)
        return [chat], [], {}, CountedIterable(iter(messages), total=len(messages), on_close=_close_zip), []
    except Exception:
        _close_zip()
        raise
