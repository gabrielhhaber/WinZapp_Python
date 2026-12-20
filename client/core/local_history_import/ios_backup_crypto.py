"""Discovery and pure-Python decryption for local iOS backups on Windows.

Reads unencrypted and password-encrypted backups created by iTunes or the
Apple Devices app using standard library plist/sqlite modules plus
``cryptography`` (already required by WinZapp).
"""

from __future__ import annotations

import atexit
import hashlib
import os
import re
import plistlib
import shutil
import sqlite3
import struct
import tempfile
import threading
import time
import urllib.parse
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Callable, Sequence

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.keywrap import InvalidUnwrap, aes_key_unwrap

from core.local_history_import.models import DiscoveredIosBackup, LocalImportError

WHATSAPP_DOMAINS = (
    "AppDomainGroup-group.net.whatsapp.WhatsApp.shared",
    "AppDomainGroup-group.net.whatsapp.WhatsAppSMB.shared",
    "AppDomain-net.whatsapp.WhatsApp",
)

_DB_MANIFEST_REL_CANDIDATES = (
    "ChatStorage.sqlite",
    "ChatStorage.sqlite-wal",
    "ChatStorage.sqlite-shm",
    "ChatStorage.sqlite.enc",
    "ContactsV2.sqlite",
    "ContactsV2.sqlite-wal",
    "ContactsV2.sqlite-shm",
    "Documents/ChatStorage.sqlite",
    "Documents/ChatStorage.sqlite-wal",
    "Documents/ChatStorage.sqlite-shm",
    "Documents/ChatStorage.sqlite.enc",
    "Documents/ContactsV2.sqlite",
    "Documents/ContactsV2.sqlite-wal",
    "Documents/ContactsV2.sqlite-shm",
)

_ZERO_IV = b"\x00" * 16
_SQLITE_EMPTY_WAL_HEADER_BYTES = 32
_MAX_EXTRACTED_DB_CACHE_ENTRIES = 2


class _CachedIosDbWorkspace:
    def __init__(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory(
            prefix="winzapp-ios-cache-", ignore_cleanup_errors=True
        )
        self.lock = threading.Lock()
        self.manifest_db: str = ""
        self.chat_db: str = ""
        self.contacts_db: str = ""
        self.uses_apple_sha1_ids: bool | None = None

    def close(self) -> None:
        try:
            self.tempdir.cleanup()
        except OSError:
            pass


_EXTRACTED_DB_CACHE_LOCK = threading.Lock()
_EXTRACTED_DB_CACHE: OrderedDict[tuple, _CachedIosDbWorkspace] = OrderedDict()


def clear_ios_extracted_db_cache() -> None:
    """Release cached temporary iOS database extractions."""
    with _EXTRACTED_DB_CACHE_LOCK:
        workspaces = list(_EXTRACTED_DB_CACHE.values())
        _EXTRACTED_DB_CACHE.clear()
    for ws in workspaces:
        ws.close()


atexit.register(clear_ios_extracted_db_cache)


def _get_or_create_cached_workspace(cache_key: tuple) -> _CachedIosDbWorkspace:
    evicted: list[_CachedIosDbWorkspace] = []
    with _EXTRACTED_DB_CACHE_LOCK:
        ws = _EXTRACTED_DB_CACHE.get(cache_key)
        if ws is not None:
            _EXTRACTED_DB_CACHE.move_to_end(cache_key)
            return ws
        ws = _CachedIosDbWorkspace()
        _EXTRACTED_DB_CACHE[cache_key] = ws
        while len(_EXTRACTED_DB_CACHE) > _MAX_EXTRACTED_DB_CACHE_ENTRIES:
            _old_key, old_ws = _EXTRACTED_DB_CACHE.popitem(last=False)
            evicted.append(old_ws)
    for old_ws in evicted:
        old_ws.close()
    return ws


def _configure_readonly_conn(conn: sqlite3.Connection) -> sqlite3.Connection:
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


def _open_sqlite_readonly(path: str) -> sqlite3.Connection:
    abs_path = os.path.abspath(path).replace("\\", "/")
    encoded = urllib.parse.quote(abs_path, safe="/:")
    for params in ("mode=ro", "mode=ro&immutable=1"):
        try:
            return _configure_readonly_conn(
                sqlite3.connect(f"file:{encoded}?{params}", uri=True)
            )
        except sqlite3.Error:
            continue
    return _configure_readonly_conn(sqlite3.connect(path))


def _normalize_media_rel_keys(rel_path: str) -> tuple[str, ...]:
    rel = (rel_path or "").replace("\\", "/").lstrip("/")
    if not rel:
        return ()
    if rel.startswith("Media/"):
        return (rel, rel[6:])
    idx = rel.find("Media/")
    if idx >= 0:
        trimmed = rel[idx:]
        return (trimmed, rel, trimmed[6:])
    return (rel, f"Media/{rel}")


def default_windows_backup_roots() -> list[str]:
    """Return existing standard Windows iTunes / Apple Devices backup roots."""
    candidates: list[str] = []
    appdata = os.environ.get("APPDATA", "")
    userprofile = os.environ.get("USERPROFILE", "")
    if appdata:
        candidates.append(os.path.join(appdata, "Apple Computer", "MobileSync", "Backup"))
    if userprofile:
        candidates.append(os.path.join(userprofile, "Apple", "MobileSync", "Backup"))
    seen: set[str] = set()
    existing: list[str] = []
    for path in candidates:
        norm = os.path.normcase(os.path.abspath(path))
        if norm not in seen and os.path.isdir(path):
            seen.add(norm)
            existing.append(path)
    return existing


def _plist_timestamp(value) -> int:
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    return 0


def discover_ios_backups(roots: Sequence[str] | None = None) -> list[DiscoveredIosBackup]:
    """Scan backup root folders for iPhone/iPad local backups, newest first."""
    scan_roots = list(roots) if roots is not None else default_windows_backup_roots()
    found: list[DiscoveredIosBackup] = []
    for root in scan_roots:
        if not root or not os.path.isdir(root):
            continue
        try:
            entries = sorted(os.listdir(root))
        except OSError:
            continue
        for name in entries:
            bdir = os.path.join(root, name)
            manifest_plist = os.path.join(bdir, "Manifest.plist")
            if not os.path.isdir(bdir) or not os.path.isfile(manifest_plist):
                continue
            try:
                with open(manifest_plist, "rb") as stream:
                    mdata = plistlib.load(stream)
            except Exception:
                continue
            device_name = ""
            product_name = ""
            last_ts = 0
            info_plist = os.path.join(bdir, "Info.plist")
            if os.path.isfile(info_plist):
                try:
                    with open(info_plist, "rb") as stream:
                        idata = plistlib.load(stream)
                    device_name = str(idata.get("Device Name") or idata.get("Display Name") or "")
                    product_name = str(idata.get("Product Name") or idata.get("Product Type") or "")
                    last_ts = _plist_timestamp(idata.get("Last Backup Date"))
                except Exception:
                    pass
            if not last_ts:
                try:
                    last_ts = int(os.path.getmtime(manifest_plist))
                except OSError:
                    last_ts = 0
            found.append(DiscoveredIosBackup(
                path=bdir,
                device_name=device_name or name,
                product_name=product_name,
                last_backup_ts=last_ts,
                encrypted=bool(mdata.get("IsEncrypted")),
            ))
    found.sort(key=lambda item: item.last_backup_ts, reverse=True)
    return found


class BackupKeyBag:
    """Parser and unwrapper for Apple's TLV-encoded ``BackupKeyBag`` blob."""

    def __init__(self, blob: bytes):
        self.attrs: dict[bytes, bytes] = {}
        self.class_records: list[dict[bytes, bytes]] = []
        self.class_keys: dict[int, bytes] = {}
        self._parse(blob)

    def _parse(self, blob: bytes) -> None:
        offset = 0
        current: dict[bytes, bytes] | None = None
        # The first UUID identifies the keybag itself (VERS, TYPE, UUID, HMCK,
        # WRAP, SALT, ITER, ... come before the class records); only later
        # UUIDs start a protection-class record.
        header_uuid_seen = False
        length = len(blob)
        while offset + 8 <= length:
            tag, val_len = struct.unpack_from(">4sI", blob, offset)
            offset += 8
            if offset + val_len > length:
                break
            value = blob[offset:offset + val_len]
            offset += val_len
            if tag == b"UUID" and not header_uuid_seen:
                header_uuid_seen = True
                self.attrs[tag] = value
            elif tag == b"UUID":
                if current is not None:
                    self.class_records.append(current)
                current = {tag: value}
            elif current is not None:
                current[tag] = value
            else:
                self.attrs[tag] = value
        if current is not None:
            self.class_records.append(current)

    @staticmethod
    def _uint32(raw: bytes | None) -> int:
        if not raw or len(raw) < 4:
            return 0
        return struct.unpack(">I", raw[:4])[0]

    def unlock(self, password: str) -> None:
        """Derive the KEK from *password* and unwrap all available class keys."""
        if not password:
            raise LocalImportError("password_required")
        pwd = password.encode("utf-8")
        dpsl = self.attrs.get(b"DPSL")
        dpic = self._uint32(self.attrs.get(b"DPIC"))
        if dpsl and dpic:
            pwd = hashlib.pbkdf2_hmac("sha256", pwd, dpsl, dpic, dklen=32)
        salt = self.attrs.get(b"SALT")
        iterations = self._uint32(self.attrs.get(b"ITER"))
        if not salt or not iterations:
            raise LocalImportError("corrupt_source")
        kek = hashlib.pbkdf2_hmac("sha1", pwd, salt, iterations, dklen=32)

        unwrapped_any = False
        for rec in self.class_records:
            wrap = self._uint32(rec.get(b"WRAP"))
            wpky = rec.get(b"WPKY")
            pclass = self._uint32(rec.get(b"CLAS"))
            if not wpky or not (wrap & 2):
                continue
            try:
                self.class_keys[pclass] = aes_key_unwrap(kek, wpky)
                unwrapped_any = True
            except InvalidUnwrap:
                continue
        if not unwrapped_any:
            raise LocalImportError("wrong_password")

    def unwrap_key(self, protection_class: int, wrapped_key: bytes) -> bytes:
        class_key = self.class_keys.get(protection_class)
        if not class_key:
            raise LocalImportError("wrong_password")
        try:
            return aes_key_unwrap(class_key, wrapped_key)
        except InvalidUnwrap as exc:
            raise LocalImportError("wrong_password") from exc


def _resolve_archiver_obj(objects: list, value):
    if isinstance(value, plistlib.UID):
        idx = value.data
        return objects[idx] if 0 <= idx < len(objects) else None
    return value


def _extract_file_crypto_info(file_blob: bytes) -> tuple[int, bytes, int]:
    """Return ``(protection_class, encryption_key_blob, expected_size)``."""
    plist = plistlib.loads(file_blob)
    objects = plist.get("$objects")
    if not isinstance(objects, list):
        raise LocalImportError("corrupt_source")

    target_dict: dict | None = None
    top = plist.get("$top") or {}
    if "root" in top:
        root_obj = _resolve_archiver_obj(objects, top["root"])
        if isinstance(root_obj, dict) and "ProtectionClass" in root_obj:
            target_dict = root_obj
    if target_dict is None:
        for obj in objects:
            if isinstance(obj, dict) and "ProtectionClass" in obj and "EncryptionKey" in obj:
                target_dict = obj
                break
    if target_dict is None:
        raise LocalImportError("corrupt_source")

    pclass = int(target_dict["ProtectionClass"])
    size = int(target_dict.get("Size", -1))
    enc_entry = _resolve_archiver_obj(objects, target_dict.get("EncryptionKey"))
    if isinstance(enc_entry, dict) and "NS.data" in enc_entry:
        enc_blob = enc_entry["NS.data"]
    elif isinstance(enc_entry, (bytes, bytearray)):
        enc_blob = bytes(enc_entry)
    else:
        raise LocalImportError("corrupt_source")
    if not isinstance(enc_blob, (bytes, bytearray)) or len(enc_blob) <= 4:
        raise LocalImportError("corrupt_source")
    return pclass, bytes(enc_blob), size


def _decrypt_cbc_bytes(raw_ciphertext: bytes, key: bytes, exact_size: int = -1) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.CBC(_ZERO_IV)).decryptor()
    plain = decryptor.update(raw_ciphertext) + decryptor.finalize()
    if exact_size >= 0:
        return plain[:exact_size]
    if plain:
        pad = plain[-1]
        if 1 <= pad <= 16 and plain.endswith(bytes([pad]) * pad):
            return plain[:-pad]
    return plain


def _decrypt_cbc_file(
    src_path: str,
    dest_path: str,
    key: bytes,
    exact_size: int = -1,
    progress_cb: Callable[[int], None] | None = None,
) -> None:
    decryptor = Cipher(algorithms.AES(key), modes.CBC(_ZERO_IV)).decryptor()
    total_written = 0
    chunks_read = 0
    total_size = 0
    if progress_cb is not None:
        try:
            total_size = os.path.getsize(src_path)
        except OSError:
            total_size = 0
    tmp_path = dest_path + ".tmp"
    try:
        with open(src_path, "rb") as src, open(tmp_path, "wb") as dst:
            pending = b""
            while True:
                chunk = src.read(262144)
                if not chunk:
                    break
                chunks_read += 1
                dec = decryptor.update(chunk)
                if pending:
                    dst.write(pending)
                    total_written += len(pending)
                pending = dec
                if chunks_read % 16 == 0:
                    if progress_cb is not None and total_size > 0:
                        progress_cb(min(99, int(total_written * 100 / total_size)))
                    time.sleep(0)
            tail = pending + decryptor.finalize()
            if exact_size >= 0:
                remaining = max(0, exact_size - total_written)
                dst.write(tail[:remaining])
            else:
                if tail:
                    pad = tail[-1]
                    if 1 <= pad <= 16 and tail.endswith(bytes([pad]) * pad):
                        tail = tail[:-pad]
                dst.write(tail)
        os.replace(tmp_path, dest_path)
        if progress_cb is not None:
            progress_cb(100)
    except Exception:
        try:
            if os.path.isfile(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


class IosBackupExtractor:
    """Read WhatsApp databases and media from a Windows iTunes/Apple Devices backup."""

    def __init__(self, backup_dir: str, password: str = ""):
        if not backup_dir or not os.path.isdir(backup_dir):
            raise LocalImportError("source_not_found")
        manifest_plist_path = os.path.join(backup_dir, "Manifest.plist")
        manifest_db_path = os.path.join(backup_dir, "Manifest.db")
        if not os.path.isfile(manifest_plist_path) or not os.path.isfile(manifest_db_path):
            raise LocalImportError("source_not_found")

        self.backup_dir = backup_dir
        with open(manifest_plist_path, "rb") as stream:
            self.manifest_plist = plistlib.load(stream)
        self.encrypted = bool(self.manifest_plist.get("IsEncrypted"))
        self.keybag: BackupKeyBag | None = None
        self._uses_apple_sha1_ids: bool | None = None

        if self.encrypted:
            if not password:
                raise LocalImportError("password_required")
            keybag_blob = self.manifest_plist.get("BackupKeyBag")
            if not isinstance(keybag_blob, (bytes, bytearray)):
                raise LocalImportError("corrupt_source")
            self.keybag = BackupKeyBag(bytes(keybag_blob))
            self.keybag.unlock(password)

        try:
            m_st = os.stat(manifest_db_path)
            m_mtime_ns, m_size = int(m_st.st_mtime_ns), int(m_st.st_size)
        except OSError:
            m_mtime_ns, m_size = 0, 0
        pwd_digest = (
            hashlib.sha256(password.encode("utf-8")).hexdigest()
            if self.encrypted
            else ""
        )
        self._cache_key = (
            os.path.normcase(os.path.abspath(backup_dir)),
            m_mtime_ns,
            m_size,
            self.encrypted,
            pwd_digest,
        )
        self._cached_ws = _get_or_create_cached_workspace(self._cache_key)
        self._tempdir = tempfile.TemporaryDirectory(
            prefix="winzapp-ios-bkp-", ignore_cleanup_errors=True
        )
        try:
            self._manifest_db = self._prepare_manifest_db(manifest_db_path)
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        try:
            self._tempdir.cleanup()
        except OSError:
            pass

    def __enter__(self) -> IosBackupExtractor:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _prepare_manifest_db(self, src_manifest_db: str) -> str:
        if not self.encrypted:
            return src_manifest_db
        with self._cached_ws.lock:
            if self._cached_ws.manifest_db and os.path.isfile(self._cached_ws.manifest_db):
                return self._cached_ws.manifest_db
            assert self.keybag is not None
            manifest_key = self.manifest_plist.get("ManifestKey")
            if not isinstance(manifest_key, (bytes, bytearray)) or len(manifest_key) <= 4:
                raise LocalImportError("corrupt_source")
            pclass = int.from_bytes(manifest_key[:4], "little")
            raw_key = self.keybag.unwrap_key(pclass, bytes(manifest_key[4:]))
            dest = os.path.join(self._cached_ws.tempdir.name, "Manifest.db")
            _decrypt_cbc_file(src_manifest_db, dest, raw_key)
            try:
                with open(dest, "rb") as stream:
                    header = stream.read(16)
            except OSError as exc:
                raise LocalImportError("corrupt_source") from exc
            if not header.startswith(b"SQLite format 3\x00"):
                raise LocalImportError("wrong_password")
            self._cached_ws.manifest_db = dest
            return dest

    def _locate_blob_path(self, file_id: str) -> str:
        # A forged Manifest.db must not point outside the backup folder.
        if not re.fullmatch(r"[0-9A-Fa-f]{40}", file_id or ""):
            return ""
        nested = os.path.join(self.backup_dir, file_id[:2], file_id)
        if os.path.isfile(nested):
            return nested
        flat = os.path.join(self.backup_dir, file_id)
        if os.path.isfile(flat):
            return flat
        return ""

    def file_size_estimate(self, file_id: str) -> int:
        """Return blob byte size on disk without reading or decrypting it."""
        src = self._locate_blob_path(file_id)
        if not src:
            return 0
        try:
            return os.path.getsize(src)
        except OSError:
            return 0

    def read_file_bytes(self, file_id: str, file_blob: bytes | None) -> bytes | None:
        src = self._locate_blob_path(file_id)
        if not src:
            return None
        if not self.encrypted:
            with open(src, "rb") as stream:
                return stream.read()
        if not file_blob or self.keybag is None:
            return None
        pclass, enc_key, size = _extract_file_crypto_info(file_blob)
        wrapped_pclass = int.from_bytes(enc_key[:4], "little") or pclass
        file_key = self.keybag.unwrap_key(wrapped_pclass, enc_key[4:])
        with open(src, "rb") as stream:
            ciphertext = stream.read()
        return _decrypt_cbc_bytes(ciphertext, file_key, exact_size=size)

    def extract_to(
        self,
        file_id: str,
        file_blob: bytes | None,
        dest_path: str,
        progress_cb: Callable[[int], None] | None = None,
    ) -> bool:
        src = self._locate_blob_path(file_id)
        if not src:
            return False
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        if not self.encrypted:
            tmp_path = dest_path + ".tmp"
            chunks_copied = 0
            total_size = 0
            copied_bytes = 0
            if progress_cb is not None:
                try:
                    total_size = os.path.getsize(src)
                except OSError:
                    total_size = 0
            try:
                with open(src, "rb") as src_stream, open(tmp_path, "wb") as dst_stream:
                    while True:
                        chunk = src_stream.read(1048576)
                        if not chunk:
                            break
                        dst_stream.write(chunk)
                        copied_bytes += len(chunk)
                        chunks_copied += 1
                        if chunks_copied % 4 == 0:
                            if progress_cb is not None and total_size > 0:
                                progress_cb(min(99, int(copied_bytes * 100 / total_size)))
                            time.sleep(0)
                shutil.copystat(src, tmp_path)
                os.replace(tmp_path, dest_path)
                if progress_cb is not None:
                    progress_cb(100)
            except Exception:
                try:
                    if os.path.isfile(tmp_path):
                        os.remove(tmp_path)
                except OSError:
                    pass
                raise
            return True
        if not file_blob or self.keybag is None:
            return False
        pclass, enc_key, size = _extract_file_crypto_info(file_blob)
        wrapped_pclass = int.from_bytes(enc_key[:4], "little") or pclass
        file_key = self.keybag.unwrap_key(wrapped_pclass, enc_key[4:])
        _decrypt_cbc_file(src, dest_path, file_key, exact_size=size, progress_cb=progress_cb)
        return True

    def extract_whatsapp_databases(
        self,
        include_media_index: bool = True,
        *,
        include_contacts: bool = True,
        progress_cb: Callable[[int], None] | None = None,
    ) -> tuple[str, str, dict[str, tuple[str, bytes | None]]]:
        """Extract ``ChatStorage.sqlite`` (+ optional ``ContactsV2.sqlite``) and
        return ``(chat_storage_path, contacts_path, media_entries)``.

        When ``include_media_index`` is ``False``, probes ``Manifest.db`` by
        deterministic Apple SHA-1 ``fileID`` primary key first so opening a
        300k-entry ``Manifest.db`` takes under a millisecond, and caches any
        required WAL/decrypted DB extraction across the dialog session.
        """
        conn = _open_sqlite_readonly(self._manifest_db)
        try:
            placeholders = ",".join("?" for _ in WHATSAPP_DOMAINS)
            rows = []
            if not include_media_index:
                pk_fids = [
                    hashlib.sha1(f"{dom}-{rel}".encode("utf-8")).hexdigest()
                    for dom in WHATSAPP_DOMAINS
                    for rel in _DB_MANIFEST_REL_CANDIDATES
                ]
                pk_marks = ",".join("?" for _ in pk_fids)
                cur = conn.execute(
                    f"SELECT fileID, domain, relativePath, flags, file FROM Files "
                    f"WHERE fileID IN ({pk_marks})",
                    pk_fids,
                )
                try:
                    rows = cur.fetchall()
                finally:
                    cur.close()
                has_chat_row = any(
                    rel_path
                    and flags != 2
                    and os.path.basename(str(rel_path).replace("\\", "/"))
                    in ("ChatStorage.sqlite", "ChatStorage.sqlite.enc")
                    for _fid, _dom, rel_path, flags, _blob in rows
                )
                if not has_chat_row:
                    sql = (
                        f"SELECT fileID, domain, relativePath, flags, file FROM Files "
                        f"WHERE domain IN ({placeholders}) "
                        f"AND (relativePath LIKE '%ChatStorage.sqlite%' "
                        f"OR relativePath LIKE '%ContactsV2.sqlite%')"
                    )
                    cur = conn.execute(sql, WHATSAPP_DOMAINS)
                    try:
                        rows = cur.fetchall()
                    finally:
                        cur.close()
            else:
                sql = (
                    f"SELECT fileID, domain, relativePath, flags, file FROM Files "
                    f"WHERE domain IN ({placeholders})"
                )
                cur = conn.execute(sql, WHATSAPP_DOMAINS)
                try:
                    rows = cur.fetchall()
                finally:
                    cur.close()
        except sqlite3.Error as exc:
            raise LocalImportError("corrupt_source") from exc
        finally:
            conn.close()

        chat_candidates: list[tuple[str, str, bytes | None, str, str]] = []
        wal_entries: dict[str, tuple[str, bytes | None]] = {}
        contacts_entry: tuple[str, bytes | None] | None = None
        contacts_wal_entries: dict[str, tuple[str, bytes | None]] = {}
        e2ee_enc_seen = False
        media_entries: dict[str, tuple[str, bytes | None]] = {}

        for file_id, domain, rel_path, flags, blob in rows:
            if not rel_path or flags == 2:
                continue
            rel_norm = rel_path.replace("\\", "/").lstrip("/")
            base = os.path.basename(rel_norm)
            if base == "ChatStorage.sqlite":
                chat_candidates.append((rel_norm, file_id, blob, str(domain or ""), str(rel_path)))
            elif base in ("ChatStorage.sqlite-wal", "ChatStorage.sqlite-shm"):
                wal_entries[base] = (file_id, blob)
            elif base == "ChatStorage.sqlite.enc":
                e2ee_enc_seen = True
            elif base == "ContactsV2.sqlite" and contacts_entry is None:
                contacts_entry = (file_id, blob)
            elif base in ("ContactsV2.sqlite-wal", "ContactsV2.sqlite-shm"):
                contacts_wal_entries[base] = (file_id, blob)
            elif "Media/" in rel_norm or rel_norm.startswith("Media/"):
                idx = rel_norm.find("Media/")
                rel_key = rel_norm[idx:] if idx >= 0 else rel_norm
                media_entries[rel_key] = (file_id, blob)
                media_entries.setdefault(rel_norm, (file_id, blob))

        if not chat_candidates:
            if e2ee_enc_seen:
                raise LocalImportError("e2ee_excluded")
            raise LocalImportError("source_not_found")

        # Prefer root ChatStorage.sqlite over nested backups if more than one exists.
        chat_candidates.sort(key=lambda item: (item[0].count("/"), len(item[0])))
        _rel, chat_fid, chat_blob, chat_domain, chat_raw_rel = chat_candidates[0]
        expected_chat_sha1 = hashlib.sha1(
            f"{chat_domain}-{chat_raw_rel}".encode("utf-8")
        ).hexdigest()
        self._uses_apple_sha1_ids = bool(str(chat_fid).lower() == expected_chat_sha1)

        non_empty_chat_wal = (
            "ChatStorage.sqlite-wal" in wal_entries
            and self.file_size_estimate(wal_entries["ChatStorage.sqlite-wal"][0])
            > _SQLITE_EMPTY_WAL_HEADER_BYTES
        )

        with self._cached_ws.lock:
            self._cached_ws.uses_apple_sha1_ids = self._uses_apple_sha1_ids
            if progress_cb is not None:
                progress_cb(10)
            if not self.encrypted and not non_empty_chat_wal:
                chat_dest = self._locate_blob_path(chat_fid)
                if not chat_dest:
                    raise LocalImportError("source_not_found")
                if progress_cb is not None:
                    progress_cb(100)
            elif self._cached_ws.chat_db and os.path.isfile(self._cached_ws.chat_db):
                chat_dest = self._cached_ws.chat_db
                if progress_cb is not None:
                    progress_cb(100)
            else:
                chat_dest = os.path.join(self._cached_ws.tempdir.name, "ChatStorage.sqlite")
                chat_cb = (
                    (lambda p: progress_cb(10 + int(max(0, min(100, p)) * 0.85)))
                    if progress_cb is not None
                    else None
                )
                if not self.extract_to(chat_fid, chat_blob, chat_dest, progress_cb=chat_cb):
                    raise LocalImportError("source_not_found")
                for suffix in ("ChatStorage.sqlite-wal", "ChatStorage.sqlite-shm"):
                    if suffix in wal_entries:
                        self.extract_to(
                            wal_entries[suffix][0],
                            wal_entries[suffix][1],
                            os.path.join(self._cached_ws.tempdir.name, suffix),
                        )
                self._cached_ws.chat_db = chat_dest
                if progress_cb is not None:
                    progress_cb(100)

            contacts_dest = ""
            if include_contacts and contacts_entry is not None:
                non_empty_contacts_wal = (
                    "ContactsV2.sqlite-wal" in contacts_wal_entries
                    and self.file_size_estimate(
                        contacts_wal_entries["ContactsV2.sqlite-wal"][0]
                    )
                    > _SQLITE_EMPTY_WAL_HEADER_BYTES
                )
                if not self.encrypted and not non_empty_contacts_wal:
                    contacts_dest = self._locate_blob_path(contacts_entry[0])
                elif self._cached_ws.contacts_db and os.path.isfile(self._cached_ws.contacts_db):
                    contacts_dest = self._cached_ws.contacts_db
                else:
                    candidate = os.path.join(self._cached_ws.tempdir.name, "ContactsV2.sqlite")
                    if self.extract_to(contacts_entry[0], contacts_entry[1], candidate):
                        for suffix in ("ContactsV2.sqlite-wal", "ContactsV2.sqlite-shm"):
                            if suffix in contacts_wal_entries:
                                self.extract_to(
                                    contacts_wal_entries[suffix][0],
                                    contacts_wal_entries[suffix][1],
                                    os.path.join(self._cached_ws.tempdir.name, suffix),
                                )
                        self._cached_ws.contacts_db = candidate
                        contacts_dest = candidate

        return chat_dest, contacts_dest, media_entries

    @staticmethod
    def _record_manifest_media_row(
        media_entries: dict[str, tuple[str, bytes | None]],
        file_id: str,
        rel_path: str | None,
        flags: int | None,
        blob: bytes | None,
        wanted: set[str] | None = None,
    ) -> None:
        if not rel_path or flags == 2:
            return
        rel_norm = rel_path.replace("\\", "/").lstrip("/")
        idx = rel_norm.find("Media/")
        rel_key = rel_norm[idx:] if idx >= 0 else rel_norm
        if wanted is not None:
            if (
                rel_key not in wanted
                and rel_norm not in wanted
                and not (rel_key.startswith("Media/") and rel_key[6:] in wanted)
            ):
                return
        media_entries[rel_key] = (file_id, blob)
        if rel_norm != rel_key:
            media_entries.setdefault(rel_norm, (file_id, blob))

    def load_media_index(
        self,
        needed_rel_paths: set[str] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        *,
        include_blobs: bool = True,
        progress_cb: Callable[[int], None] | None = None,
    ) -> dict[str, tuple[str, bytes | None]]:
        """Stream ``Manifest.db`` media entries, optionally filtered to *needed_rel_paths*.

        For bounded filtered requests, uses Apple's deterministic SHA-1 ``fileID``
        primary-key lookup. The ``relativePath`` scan fallback runs only for
        synthetic fixtures that do not use Apple SHA-1 ``fileID``s, avoiding
        expensive scans when deleted media files are absent from real backups.
        """
        if needed_rel_paths is not None and not needed_rel_paths:
            return {}
        wanted: set[str] | None = None
        if needed_rel_paths is not None:
            wanted = set()
            for rel in needed_rel_paths:
                wanted.update(_normalize_media_rel_keys(rel))
            if not wanted:
                return {}

        read_blobs = bool(self.encrypted and include_blobs)
        blob_col = "file" if read_blobs else "NULL"

        media_entries: dict[str, tuple[str, bytes | None]] = {}
        conn = _open_sqlite_readonly(self._manifest_db)
        try:
            placeholders = ",".join("?" for _ in WHATSAPP_DOMAINS)

            if needed_rel_paths is not None and 0 < len(needed_rel_paths) <= 5000:
                per_rel_cands: list[tuple[str, tuple[str, ...], list[str]]] = []
                all_fids: list[str] = []
                seen_fids: set[str] = set()
                for rel in needed_rel_paths:
                    rel_clean = (rel or "").replace("\\", "/").lstrip("/")
                    if not rel_clean:
                        continue
                    cands: list[str] = []
                    for cand in (
                        rel_clean,
                        f"Message/{rel_clean}",
                        f"Media/{rel_clean}",
                        f"Message/Media/{rel_clean}",
                        f"Library/{rel_clean}",
                        f"Library/Media/{rel_clean}",
                    ):
                        if cand not in cands:
                            cands.append(cand)
                    if rel_clean.startswith("Media/"):
                        stripped = rel_clean[6:]
                        if stripped:
                            for cand in (stripped, f"Message/{stripped}", f"Library/{stripped}"):
                                if cand not in cands:
                                    cands.append(cand)
                    norm_keys = _normalize_media_rel_keys(rel_clean)
                    per_rel_cands.append((rel_clean, norm_keys, cands))
                    for domain in WHATSAPP_DOMAINS:
                        for cand in cands:
                            fid = hashlib.sha1(f"{domain}-{cand}".encode("utf-8")).hexdigest()
                            if fid not in seen_fids:
                                seen_fids.add(fid)
                                all_fids.append(fid)

                for i in range(0, len(all_fids), 400):
                    if cancel_check is not None and cancel_check():
                        raise LocalImportError("cancelled")
                    chunk = all_fids[i:i + 400]
                    fid_marks = ",".join("?" for _ in chunk)
                    cur = conn.execute(
                        f"SELECT fileID, relativePath, flags, {blob_col} FROM Files "
                        f"WHERE fileID IN ({fid_marks})",
                        chunk,
                    )
                    try:
                        for file_id, rel_path, flags, blob in cur.fetchall():
                            self._record_manifest_media_row(
                                media_entries, file_id, rel_path, flags, blob, wanted
                            )
                    finally:
                        cur.close()
                    if progress_cb is not None and all_fids:
                        progress_cb(min(99, int((i + len(chunk)) * 100 / len(all_fids))))
                    if i + 400 < len(all_fids):
                        time.sleep(0)

                uses_sha1 = (
                    self._uses_apple_sha1_ids
                    if self._uses_apple_sha1_ids is not None
                    else self._cached_ws.uses_apple_sha1_ids
                )
                if not uses_sha1:
                    unmatched_cands: list[str] = []
                    seen_unmatched: set[str] = set()
                    for _rel_clean, norm_keys, cands in per_rel_cands:
                        if any(k in media_entries for k in norm_keys):
                            continue
                        for cand in cands:
                            if cand not in seen_unmatched:
                                seen_unmatched.add(cand)
                                unmatched_cands.append(cand)

                    for i in range(0, len(unmatched_cands), 400):
                        if cancel_check is not None and cancel_check():
                            raise LocalImportError("cancelled")
                        chunk = unmatched_cands[i:i + 400]
                        cand_marks = ",".join("?" for _ in chunk)
                        cur = conn.execute(
                            f"SELECT fileID, relativePath, flags, {blob_col} FROM Files "
                            f"WHERE domain IN ({placeholders}) AND relativePath IN ({cand_marks})",
                            (*WHATSAPP_DOMAINS, *chunk),
                        )
                        try:
                            for file_id, rel_path, flags, blob in cur.fetchall():
                                self._record_manifest_media_row(
                                    media_entries, file_id, rel_path, flags, blob, wanted
                                )
                        finally:
                            cur.close()
                        if i + 400 < len(unmatched_cands):
                            time.sleep(0)
                return media_entries

            sql = (
                f"SELECT fileID, relativePath, flags, {blob_col} FROM Files "
                f"WHERE domain IN ({placeholders}) "
                f"AND relativePath LIKE '%Media/%'"
            )
            cur = conn.execute(sql, WHATSAPP_DOMAINS)
            seen_manifest_rows = 0
            try:
                while True:
                    if cancel_check is not None and cancel_check():
                        raise LocalImportError("cancelled")
                    batch = cur.fetchmany(4000)
                    if not batch:
                        break
                    seen_manifest_rows += len(batch)
                    for file_id, rel_path, flags, blob in batch:
                        self._record_manifest_media_row(
                            media_entries, file_id, rel_path, flags, blob, wanted
                        )
                    if progress_cb is not None:
                        progress_cb(min(95, int(seen_manifest_rows * 100 / (seen_manifest_rows + 40000))))
                    time.sleep(0)
            finally:
                cur.close()
            if progress_cb is not None:
                progress_cb(100)
        except sqlite3.Error as exc:
            raise LocalImportError("corrupt_source") from exc
        finally:
            conn.close()
        return media_entries


class IosBackupMediaLookup:
    """On-demand resolver backed by Manifest.db entries (no upfront closure explosion)."""

    def __init__(self, extractor: IosBackupExtractor, entries: dict[str, tuple[str, bytes | None]]):
        self._extractor = extractor
        self._entries = entries

    def resolve(self, rel: str) -> tuple[Callable[[], bytes | None] | None, int]:
        for candidate_key in _normalize_media_rel_keys(rel):
            entry = self._entries.get(candidate_key)
            if entry is not None:
                fid, blob = entry
                return (
                    (lambda f=fid, b=blob: self._extractor.read_file_bytes(f, b)),
                    self._extractor.file_size_estimate(fid),
                )
        return None, 0
