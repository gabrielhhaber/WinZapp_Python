"""Crypto tests for local iPhone backups and Android .crypt15 decryption."""

from __future__ import annotations

import hashlib
import hmac
import os
import plistlib
import sqlite3
import struct
import zlib
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.keywrap import aes_key_wrap

from core.local_history_import.android_crypt15 import (
    SQLITE_MAGIC,
    decrypt_crypt15,
    encryption_loop,
    parse_64_digit_key,
)
from core.local_history_import.ios_backup_crypto import (
    IosBackupExtractor,
    discover_ios_backups,
)
from core.local_history_import.models import LocalImportError


def _pad_pkcs7(data: bytes) -> bytes:
    pad = 16 - (len(data) % 16)
    return data + bytes([pad]) * pad


def _encrypt_cbc(data: bytes, key: bytes) -> bytes:
    enc = Cipher(algorithms.AES(key), modes.CBC(b"\x00" * 16)).encryptor()
    return enc.update(_pad_pkcs7(data)) + enc.finalize()


def _tlv(tag: bytes, value: bytes) -> bytes:
    return struct.pack(">4sI", tag, len(value)) + value


def _build_synthetic_ios_backup(
    root: str,
    *,
    encrypted: bool,
    password: str = "secret-ios",
    files: dict[tuple[str, str], bytes],
) -> str:
    bdir = os.path.join(root, "backup-1")
    os.makedirs(bdir, exist_ok=True)
    with open(os.path.join(bdir, "Info.plist"), "wb") as stream:
        plistlib.dump(
            {
                "Device Name": "Test iPhone",
                "Product Name": "iPhone 15",
                "Last Backup Date": datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc),
            },
            stream,
        )

    manifest_db_plain = os.path.join(root, "Manifest_plain.db")
    conn = sqlite3.connect(manifest_db_plain)
    conn.execute(
        "CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)"
    )

    class_key = os.urandom(32)
    for (domain, rel_path), content in files.items():
        fid = hashlib.sha1(f"{domain}-{rel_path}".encode("utf-8")).hexdigest()
        subdir = os.path.join(bdir, fid[:2])
        os.makedirs(subdir, exist_ok=True)
        if encrypted:
            file_key = os.urandom(32)
            wrapped_fk = aes_key_wrap(class_key, file_key)
            enc_key_blob = struct.pack("<I", 3) + wrapped_fk
            file_blob = plistlib.dumps({
                "$version": 100000,
                "$archiver": "NSKeyedArchiver",
                "$top": {"root": plistlib.UID(1)},
                "$objects": [
                    "$null",
                    {
                        "ProtectionClass": 3,
                        "Size": len(content),
                        "EncryptionKey": plistlib.UID(2),
                    },
                    {"NS.data": enc_key_blob},
                ],
            }, fmt=plistlib.FMT_BINARY)
            payload = _encrypt_cbc(content, file_key)
        else:
            file_blob = b""
            payload = content

        with open(os.path.join(subdir, fid), "wb") as stream:
            stream.write(payload)
        conn.execute(
            "INSERT INTO Files (fileID, domain, relativePath, flags, file) VALUES (?, ?, ?, 1, ?)",
            (fid, domain, rel_path, file_blob),
        )
    conn.commit()
    conn.close()

    with open(manifest_db_plain, "rb") as stream:
        manifest_bytes = stream.read()

    if encrypted:
        dpsl = b"dpsl_salt_012345"
        dpic = 200
        salt = b"keybag_salt_0123"
        iterations = 100
        round1 = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), dpsl, dpic, dklen=32)
        kek = hashlib.pbkdf2_hmac("sha1", round1, salt, iterations, dklen=32)
        wpky = aes_key_wrap(kek, class_key)
        keybag = (
            _tlv(b"VERS", struct.pack(">I", 3))
            + _tlv(b"TYPE", struct.pack(">I", 1))
            + _tlv(b"UUID", os.urandom(16))
            + _tlv(b"HMCK", os.urandom(40))
            + _tlv(b"WRAP", struct.pack(">I", 1))
            + _tlv(b"SALT", salt)
            + _tlv(b"ITER", struct.pack(">I", iterations))
            + _tlv(b"DPWT", struct.pack(">I", 0))
            + _tlv(b"DPIC", struct.pack(">I", dpic))
            + _tlv(b"DPSL", dpsl)
            + _tlv(b"UUID", os.urandom(16))
            + _tlv(b"CLAS", struct.pack(">I", 3))
            + _tlv(b"WRAP", struct.pack(">I", 2))
            + _tlv(b"WPKY", wpky)
        )
        mkey_plain = os.urandom(32)
        manifest_key = struct.pack("<I", 3) + aes_key_wrap(class_key, mkey_plain)
        with open(os.path.join(bdir, "Manifest.db"), "wb") as stream:
            stream.write(_encrypt_cbc(manifest_bytes, mkey_plain))
        with open(os.path.join(bdir, "Manifest.plist"), "wb") as stream:
            plistlib.dump(
                {
                    "IsEncrypted": True,
                    "BackupKeyBag": keybag,
                    "ManifestKey": manifest_key,
                },
                stream,
            )
    else:
        with open(os.path.join(bdir, "Manifest.db"), "wb") as stream:
            stream.write(manifest_bytes)
        with open(os.path.join(bdir, "Manifest.plist"), "wb") as stream:
            plistlib.dump({"IsEncrypted": False}, stream)

    return bdir


def _make_crypt15(sqlite_bytes: bytes, hex_key: str, *, use_hkdf_prk: bool = True, use_hsm_field: bool = True, trailer: bytes = b"") -> bytes:
    root_key = bytes.fromhex(hex_key)
    if use_hkdf_prk:
        prk = hmac.new(bytes(32), root_key, hashlib.sha256).digest()
        aes_key = encryption_loop(prk, b"backup encryption", 32)
    else:
        aes_key = encryption_loop(root_key, b"backup encryption", 32)

    iv = b"\x11" * 16
    compressed = zlib.compress(sqlite_bytes)
    ciphertext = AESGCM(aes_key).encrypt(iv, compressed, None)

    if use_hsm_field:
        sub = bytes([(1 << 3) | 2, len(iv)]) + iv
        top = bytes([(1 << 3) | 0, 1, (3 << 3) | 2, len(sub)]) + sub
    else:
        sub = bytes([(5 << 3) | 2, len(iv)]) + iv
        top = bytes([(1 << 3) | 0, 0, (2 << 3) | 2, len(sub)]) + sub

    return bytes([len(top), 1]) + top + ciphertext + trailer


class TestIosBackupCrypto:
    def test_discover_and_extract_unencrypted_backup(self, tmp_dir):
        chat_bytes = SQLITE_MAGIC + b"dummy-sqlite-payload"
        bdir = _build_synthetic_ios_backup(
            str(tmp_dir),
            encrypted=False,
            files={
                ("AppDomainGroup-group.net.whatsapp.WhatsApp.shared", "ChatStorage.sqlite"): chat_bytes,
                ("AppDomainGroup-group.net.whatsapp.WhatsApp.shared", "Media/photo.jpg"): b"jpgbytes",
            },
        )
        found = discover_ios_backups([str(tmp_dir)])
        assert len(found) == 1
        assert found[0].device_name == "Test iPhone"
        assert found[0].encrypted is False

        with IosBackupExtractor(bdir) as ext:
            chat_db, _contacts, media_entries = ext.extract_whatsapp_databases()
            assert open(chat_db, "rb").read() == chat_bytes
            fid, blob = media_entries["Media/photo.jpg"]
            assert ext.read_file_bytes(fid, blob) == b"jpgbytes"

    def test_encrypted_backup_requires_and_verifies_password(self, tmp_dir):
        chat_bytes = SQLITE_MAGIC + b"encrypted-chat-storage-payload"
        bdir = _build_synthetic_ios_backup(
            str(tmp_dir),
            encrypted=True,
            password="correct-horse-battery",
            files={
                ("AppDomainGroup-group.net.whatsapp.WhatsApp.shared", "ChatStorage.sqlite"): chat_bytes,
                ("AppDomainGroup-group.net.whatsapp.WhatsApp.shared", "Media/a.opus"): b"opusdata",
            },
        )
        with pytest.raises(LocalImportError) as exc_missing:
            IosBackupExtractor(bdir, password="")
        assert exc_missing.value.code == "password_required"

        with pytest.raises(LocalImportError) as exc_wrong:
            IosBackupExtractor(bdir, password="wrong-password")
        assert exc_wrong.value.code == "wrong_password"

        with IosBackupExtractor(bdir, password="correct-horse-battery") as ext:
            chat_db, _contacts, media_entries = ext.extract_whatsapp_databases()
            assert open(chat_db, "rb").read() == chat_bytes
            fid, blob = media_entries["Media/a.opus"]
            assert ext.read_file_bytes(fid, blob) == b"opusdata"

    def test_e2ee_icloud_backup_reports_e2ee_excluded(self, tmp_dir):
        bdir = _build_synthetic_ios_backup(
            str(tmp_dir),
            encrypted=False,
            files={
                ("AppDomainGroup-group.net.whatsapp.WhatsApp.shared", "ChatStorage.sqlite.enc"): b"enc",
            },
        )
        with IosBackupExtractor(bdir) as ext:
            with pytest.raises(LocalImportError) as exc:
                ext.extract_whatsapp_databases()
            assert exc.value.code == "e2ee_excluded"


class TestAndroidCrypt15:
    def test_parse_64_digit_key_accepts_spaces_and_hyphens(self):
        raw = "0123-4567 89ab cdef " * 4
        parsed = parse_64_digit_key(raw)
        assert len(parsed) == 32

        with pytest.raises(LocalImportError) as exc:
            parse_64_digit_key("abcd")
        assert exc.value.code == "invalid_key"

    @pytest.mark.parametrize("use_hkdf,use_hsm,trailer", [
        (True, True, b""),
        (False, False, b""),
        (True, True, b"\x00" * 16),
    ])
    def test_decrypt_crypt15_round_trip(self, tmp_dir, use_hkdf, use_hsm, trailer):
        hex_key = "a1b2c3d4e5f60718" * 4
        sqlite_db = str(tmp_dir / "orig.db")
        conn = sqlite3.connect(sqlite_db)
        conn.execute("CREATE TABLE t (x TEXT)")
        conn.execute("INSERT INTO t VALUES ('hello')")
        conn.commit()
        conn.close()
        sqlite_bytes = open(sqlite_db, "rb").read()

        crypt_path = str(tmp_dir / "msgstore.db.crypt15")
        out_path = str(tmp_dir / "decoded.db")
        with open(crypt_path, "wb") as stream:
            stream.write(_make_crypt15(
                sqlite_bytes, hex_key, use_hkdf_prk=use_hkdf, use_hsm_field=use_hsm, trailer=trailer
            ))

        decrypt_crypt15(crypt_path, out_path, hex_key)
        assert open(out_path, "rb").read() == sqlite_bytes

    def test_decrypt_crypt15_rejects_wrong_key(self, tmp_dir):
        hex_key = "a1b2c3d4e5f60718" * 4
        wrong_key = "0000000000000000" * 4
        crypt_path = str(tmp_dir / "msgstore.db.crypt15")
        with open(crypt_path, "wb") as stream:
            stream.write(_make_crypt15(SQLITE_MAGIC + b"x" * 64, hex_key))

        with pytest.raises(LocalImportError) as exc:
            decrypt_crypt15(crypt_path, str(tmp_dir / "out.db"), wrong_key)
        assert exc.value.code == "wrong_password"


def test_keybag_header_uuid_does_not_start_a_class_record():
    from core.local_history_import.ios_backup_crypto import BackupKeyBag

    def tlv(tag, value):
        return tag + struct.pack(">I", len(value)) + value

    blob = (
        tlv(b"VERS", struct.pack(">I", 3)) + tlv(b"TYPE", struct.pack(">I", 1))
        + tlv(b"UUID", b"h" * 16) + tlv(b"SALT", b"s" * 20) + tlv(b"ITER", struct.pack(">I", 10))
        + tlv(b"DPIC", struct.pack(">I", 5)) + tlv(b"DPSL", b"d" * 20)
        + tlv(b"UUID", b"c" * 16) + tlv(b"CLAS", struct.pack(">I", 3)) + tlv(b"WPKY", b"w" * 40)
    )
    bag = BackupKeyBag(blob)
    assert {b"SALT", b"ITER", b"DPIC", b"DPSL"} <= set(bag.attrs)
    assert len(bag.class_records) == 1 and bag.class_records[0][b"CLAS"] == struct.pack(">I", 3)
