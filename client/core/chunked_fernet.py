"""Fernet for large data, without stopping the whole program.

``Fernet.encrypt()`` and ``decrypt()`` handle the data in a few native calls that
keep Python's global lock from start to end. For a video of hundreds of megabytes
that is seconds during which no thread runs, the window's included, even when the
work was started on a worker: 638 MB held everything for 2.5 s in a measurement,
and a download of that size froze WinZapp and the screen reader for 4.6 s.

Here the same steps run in pieces of CHUNK bytes, and the other threads run
between them. The token is a normal Fernet token (version, time, IV,
AES-128-CBC with PKCS7, HMAC-SHA256, URL-safe base64): what one side writes the
other reads, so files already on disk need nothing. Only the exact text a writer
produces is read: a token with line breaks or stray padding, which Fernet lets
through, is refused here.
"""

import base64
import binascii
import hmac as _hmac
import os
import struct
import time

from cryptography.fernet import InvalidToken
from cryptography.hazmat.primitives import hashes, hmac, padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

#: A multiple of 3 (whole base64 groups), 4 and 16 (AES blocks).
CHUNK = 768 * 1024
#: Below this the plain Fernet call is over in a few milliseconds.
LARGE = 1024 * 1024

_VERSION = b"\x80"
_HEADER = 25        # version, time, IV
_MAC = 32


def _keys(key):
    raw = base64.urlsafe_b64decode(key)
    if len(raw) != 32:
        raise ValueError("Fernet key must be 32 url-safe base64-encoded bytes.")
    return raw[:16], raw[16:]


def encrypt(data: bytes, key) -> bytes:
    """A Fernet token of *data*."""
    signing, secret = _keys(key)
    iv = os.urandom(16)
    header = _VERSION + struct.pack(">Q", int(time.time())) + iv
    cipher = Cipher(algorithms.AES(secret), modes.CBC(iv)).encryptor()
    padder = padding.PKCS7(128).padder()
    mac = hmac.HMAC(signing, hashes.SHA256())
    mac.update(header)

    pieces = []
    pending = header        # not yet a whole number of base64 groups

    def emit(block, last=False):
        nonlocal pending
        block = pending + block
        whole = len(block) if last else len(block) - len(block) % 3
        pieces.append(base64.urlsafe_b64encode(block[:whole]))
        pending = block[whole:]

    view = memoryview(data)
    for start in range(0, len(view), CHUNK):
        block = cipher.update(padder.update(view[start:start + CHUNK]))
        mac.update(block)
        emit(block)
    block = cipher.update(padder.finalize()) + cipher.finalize()
    mac.update(block)
    emit(block + mac.finalize(), last=True)
    # join() gives the lock up while it copies this much.
    return b"".join(pieces)


def decrypt(token, key) -> bytes:
    """The data of a Fernet *token*. Raises InvalidToken like Fernet does: the
    signature is checked before anything is returned."""
    signing, secret = _keys(key)
    if isinstance(token, str):
        token = token.encode("ascii", "replace")
    view = memoryview(token)
    if len(view) % 4:
        raise InvalidToken
    mac = hmac.HMAC(signing, hashes.SHA256())
    unpadder = padding.PKCS7(128).unpadder()
    cipher = None
    pieces = []
    held = b""              # the signature is the last 32 bytes: never decrypted
    try:
        for start in range(0, len(view), CHUNK):
            block = held + base64.b64decode(
                bytes(view[start:start + CHUNK]).translate(_URLSAFE), validate=True)
            if cipher is None:
                if len(block) < _HEADER + _MAC or block[:1] != _VERSION:
                    raise InvalidToken
                mac.update(block[:_HEADER])
                cipher = Cipher(algorithms.AES(secret),
                                modes.CBC(block[9:_HEADER])).decryptor()
                block = block[_HEADER:]
            held = block[-_MAC:]
            block = block[:-_MAC]
            mac.update(block)
            pieces.append(unpadder.update(cipher.update(block)))
        if cipher is None or not _hmac.compare_digest(mac.finalize(), held):
            raise InvalidToken
        pieces.append(unpadder.update(cipher.finalize()) + unpadder.finalize())
    except (binascii.Error, ValueError) as error:
        raise InvalidToken from error
    return b"".join(pieces)


_URLSAFE = bytes.maketrans(b"-_", b"+/")
