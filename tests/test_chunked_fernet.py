"""Large media is encrypted in pieces, as an ordinary Fernet token."""

import os

import pytest
from cryptography.fernet import Fernet, InvalidToken

from core import chunked_fernet
from core.utils import decrypt_bytes, encrypt

KEY = Fernet.generate_key()
CHUNK = chunked_fernet.CHUNK
SIZES = [0, 1, 2, 15, 16, 17, 31, 1000, CHUNK - 1, CHUNK, CHUNK + 1, 3 * CHUNK + 5]


@pytest.mark.parametrize("size", SIZES)
def test_fernet_reads_what_is_written_in_pieces(size):
    data = os.urandom(size)
    assert Fernet(KEY).decrypt(chunked_fernet.encrypt(data, KEY)) == data


@pytest.mark.parametrize("size", SIZES)
def test_files_already_on_disk_are_read(size):
    data = os.urandom(size)
    assert chunked_fernet.decrypt(Fernet(KEY).encrypt(data), KEY) == data


def test_a_signature_split_between_two_pieces_is_not_decrypted():
    # Token sizes around a piece boundary, so the last 32 bytes straddle it.
    raw = CHUNK // 4 * 3
    for extra in range(-80, 81, 16):
        data = os.urandom(raw + extra)
        assert chunked_fernet.decrypt(Fernet(KEY).encrypt(data), KEY) == data


@pytest.mark.parametrize("change", [
    lambda t: t[:-4],
    lambda t: t[:-3],
    lambda t: t[:200] + (b"A" if t[200:201] != b"A" else b"B") + t[201:],
    lambda t: t[:-20] + (b"A" if t[-20:-19] != b"A" else b"B") + t[-19:],
    lambda t: b"AAAA" + t[4:],
    lambda t: t[:300] + b"!" + t[301:],
    lambda t: b"",
    lambda t: b"abcd",
])
def test_a_damaged_token_is_refused_like_fernet_does(change):
    token = change(Fernet(KEY).encrypt(os.urandom(2 * CHUNK)))
    with pytest.raises(InvalidToken):
        chunked_fernet.decrypt(token, KEY)
    with pytest.raises(InvalidToken):
        Fernet(KEY).decrypt(token)


def test_another_key_is_refused():
    with pytest.raises(InvalidToken):
        chunked_fernet.decrypt(chunked_fernet.encrypt(b"x" * 100, KEY), Fernet.generate_key())


def test_the_shared_functions_use_pieces_only_for_large_data(monkeypatch):
    calls = []
    real_encrypt, real_decrypt = chunked_fernet.encrypt, chunked_fernet.decrypt
    monkeypatch.setattr(chunked_fernet, "encrypt",
                        lambda d, k: calls.append("e") or real_encrypt(d, k))
    monkeypatch.setattr(chunked_fernet, "decrypt",
                        lambda d, k: calls.append("d") or real_decrypt(d, k))
    small, large = b"voice" * 100, os.urandom(chunked_fernet.LARGE)
    assert decrypt_bytes(encrypt(small, KEY), KEY) == small
    assert calls == []
    assert decrypt_bytes(encrypt(large, KEY), KEY) == large
    assert calls == ["e", "d"]


def test_no_native_call_gets_more_than_one_piece(monkeypatch):
    """What keeps the other threads running: the lock is let go between pieces."""
    sizes = []
    real = chunked_fernet.base64.urlsafe_b64encode
    monkeypatch.setattr(chunked_fernet.base64, "urlsafe_b64encode",
                        lambda b: sizes.append(len(b)) or real(b))
    chunked_fernet.encrypt(os.urandom(5 * CHUNK), KEY)
    assert len(sizes) >= 5 and max(sizes) <= CHUNK + 64
