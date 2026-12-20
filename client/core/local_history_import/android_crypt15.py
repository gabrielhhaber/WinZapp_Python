"""Pure-Python decryption for WhatsApp Android ``.crypt15`` backup files.

Supports 64-digit end-to-end encryption keys without root access, using
Python's ``hmac``/``zlib`` and ``cryptography``'s ``AESGCM``.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from core.local_history_import.models import LocalImportError

SQLITE_MAGIC = b"SQLite format 3\x00"


def parse_64_digit_key(raw: str) -> bytes:
    """Parse a 64-hex-character key (spaces and hyphens ignored) into 32 bytes."""
    if not isinstance(raw, str):
        raise LocalImportError("invalid_key")
    cleaned = "".join(ch for ch in raw.strip() if ch not in " \t\r\n-")
    if len(cleaned) != 64:
        raise LocalImportError("invalid_key")
    try:
        return bytes.fromhex(cleaned)
    except ValueError as exc:
        raise LocalImportError("invalid_key") from exc


def encryption_loop(first_iteration_data: bytes, message: bytes, output_bytes: int = 32) -> bytes:
    """WhatsApp's iterative HMAC-SHA256 key derivation loop."""
    result = b""
    iter_data = b""
    counter = 1
    while len(result) < output_bytes:
        digest = hmac.new(
            first_iteration_data,
            iter_data + message + bytes([counter]),
            hashlib.sha256,
        ).digest()
        iter_data = digest
        result += digest
        counter += 1
    return result[:output_bytes]


def derive_crypt15_candidates(root_key: bytes) -> tuple[bytes, bytes]:
    """Return candidate 32-byte AES-GCM keys derived from *root_key*."""
    prk = hmac.new(bytes(32), root_key, hashlib.sha256).digest()
    return (
        encryption_loop(prk, b"backup encryption", 32),
        encryption_loop(root_key, b"backup encryption", 32),
    )


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while pos < len(buf):
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return value, pos
        shift += 7
        if shift > 63:
            break
    raise ValueError("truncated varint")


def _parse_proto_fields(buf: bytes) -> dict[int, list[bytes | int]]:
    fields: dict[int, list[bytes | int]] = {}
    pos = 0
    end = len(buf)
    while pos < end:
        tag, pos = _read_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:
            val, pos = _read_varint(buf, pos)
            fields.setdefault(field_num, []).append(val)
        elif wire_type == 2:
            length, pos = _read_varint(buf, pos)
            if pos + length > end:
                raise ValueError("truncated length-delimited field")
            fields.setdefault(field_num, []).append(buf[pos:pos + length])
            pos += length
        elif wire_type == 5:
            if pos + 4 > end:
                raise ValueError("truncated fixed32")
            pos += 4
        elif wire_type == 1:
            if pos + 8 > end:
                raise ValueError("truncated fixed64")
            pos += 8
        else:
            raise ValueError(f"unsupported wire type {wire_type}")
    return fields


def _extract_iv_from_prefix(proto_bytes: bytes) -> bytes:
    top = _parse_proto_fields(proto_bytes)
    # Field 3: HsmControlledKeyData { optional bytes encryption_iv = 1; }
    for blob in top.get(3, ()):
        if isinstance(blob, bytes):
            sub = _parse_proto_fields(blob)
            for iv in sub.get(1, ()):
                if isinstance(iv, bytes) and len(iv) in (12, 16):
                    return iv
    # Field 2: WaProvidedKeyData { ... optional bytes encryption_iv = 5; }
    for blob in top.get(2, ()):
        if isinstance(blob, bytes):
            sub = _parse_proto_fields(blob)
            for iv in sub.get(5, ()):
                if isinstance(iv, bytes) and len(iv) in (12, 16):
                    return iv
    return b""


def parse_crypt15_header(data: bytes) -> list[tuple[bytes, int]]:
    """Return candidate ``(iv, payload_offset)`` pairs from a ``.crypt15`` header."""
    if len(data) < 32:
        raise LocalImportError("corrupt_source")
    proto_len = data[0]
    if proto_len <= 0 or proto_len + 2 >= len(data):
        raise LocalImportError("corrupt_source")

    candidates: list[tuple[bytes, int]] = []
    # Layout A: [proto_len][backup_type][BackupPrefix proto_len bytes][ciphertext...]
    # Layout B: [proto_len][BackupPrefix proto_len bytes][ciphertext...]
    for start_offset in (2, 1):
        end_offset = start_offset + proto_len
        if end_offset >= len(data):
            continue
        try:
            iv = _extract_iv_from_prefix(data[start_offset:end_offset])
        except ValueError:
            iv = b""
        if iv:
            candidates.append((iv, end_offset))
    if not candidates:
        raise LocalImportError("unsupported_format")
    return candidates


def _decompress_sqlite(raw: bytes) -> bytes:
    for wbits in (zlib.MAX_WBITS | 32, zlib.MAX_WBITS, -zlib.MAX_WBITS):
        try:
            plain = zlib.decompressobj(wbits).decompress(raw)
            if plain.startswith(SQLITE_MAGIC):
                return plain
        except zlib.error:
            continue
    if raw.startswith(SQLITE_MAGIC):
        return raw
    raise LocalImportError("corrupt_source")


def decrypt_crypt15(src_path: str, dest_path: str, hex_key: str) -> None:
    """Decrypt a ``.crypt15`` file using *hex_key* and write SQLite to *dest_path*."""
    if not src_path or not os.path.isfile(src_path):
        raise LocalImportError("source_not_found")
    root_key = parse_64_digit_key(hex_key)
    with open(src_path, "rb") as stream:
        raw = stream.read()

    header_candidates = parse_crypt15_header(raw)
    key_candidates = derive_crypt15_candidates(root_key)

    decrypted: bytes | None = None
    for iv, offset in header_candidates:
        body = raw[offset:]
        if len(body) <= 16:
            continue
        # Try standard [ciphertext][16B GCM tag] and optional 16B checksum trailer.
        slices = [body]
        if len(body) > 32:
            slices.append(body[:-16])
        for candidate_key in key_candidates:
            aesgcm = AESGCM(candidate_key)
            for payload in slices:
                try:
                    decrypted = aesgcm.decrypt(iv, payload, None)
                    break
                except InvalidTag:
                    continue
            if decrypted is not None:
                break
        if decrypted is not None:
            break

    if decrypted is None:
        raise LocalImportError("wrong_password")

    sqlite_bytes = _decompress_sqlite(decrypted)
    tmp_path = dest_path + ".tmp"
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    try:
        with open(tmp_path, "wb") as stream:
            stream.write(sqlite_bytes)
        os.replace(tmp_path, dest_path)
    except Exception:
        try:
            if os.path.isfile(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise
