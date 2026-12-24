"""Settings > Armazenamento: use the Save As copy instead of WinZapp's own.

Asked for after a 424 MB document saved to D:\\ was lost because the media
cache on C: was full: with the option on, a message's cache file stops holding
a second, encrypted copy of a file the user saved, and holds a link to that
copy instead (core/media_link.py). Every reader decrypts through
core.utils.decrypt_bytes(), which follows the link; a link whose copy was
deleted, moved or replaced is not usable, and the file is downloaded again.

ConversationsPanel is a wx.Panel, so the Save As worker is called unbound on
a stub, as in tests/test_save_as_disk_full.py.
"""

import hashlib
import os
import types

import pytest
from cryptography.fernet import Fernet

import ui.conversations as conversations_module
import ui.conversation_panel.media_files as media_files_module
from core import media_failure, media_link
from core.media_link import (
    LINK_MAGIC,
    SavedCopy,
    SavedCopyMissing,
    can_be_fetched_again,
    link_cache_to_saved_copy,
    link_is_intact,
    link_payload,
    parse_link,
    use_saved_copy_enabled,
)
from core.media_save import is_usable_cache_file, write_file_atomically
from core.utils import DEFAULT_SETTINGS, decrypt_bytes, encrypt
from ui.conversations import ConversationsPanel


@pytest.fixture
def saved(tmp_path):
    path = tmp_path / "D" / "sounds.rar"
    path.parent.mkdir()
    path.write_bytes(b"conteudo do rar")
    return path


def _link_file(tmp_path, saved_path, name="3EB0.wzmedia"):
    cache = tmp_path / "cache" / name
    cache.parent.mkdir(exist_ok=True)
    assert _link(cache, saved_path)
    return cache


def _link(cache, saved_path):
    return link_cache_to_saved_copy(str(cache), str(saved_path), saved_path.read_bytes(),
                                    saved_path.stat().st_mtime_ns)


def _payload(saved_path):
    info, content = saved_path.stat(), saved_path.read_bytes()
    return link_payload(SavedCopy(str(saved_path), info.st_size, info.st_mtime_ns,
                                  hashlib.sha256(content).hexdigest()))


def _set_date(path, mtime_ns):
    os.utime(path, ns=(mtime_ns, mtime_ns))


# ---------------------------------------------------------------- the link


class TestTheLinkFormat:
    def test_round_trip(self, saved):
        copy = SavedCopy(str(saved), 15, 123456789, "ab12")
        payload = link_payload(copy)
        assert payload.startswith(LINK_MAGIC)
        assert parse_link(payload) == copy

    def test_an_encrypted_cache_file_is_not_a_link(self):
        token = encrypt(b"arquivo", Fernet.generate_key())
        assert parse_link(token) is None

    @pytest.mark.parametrize("data", [
        b"", LINK_MAGIC, LINK_MAGIC + b"x\n1\nab\nC:\\a", LINK_MAGIC + b"5\n1\nab\n",
        LINK_MAGIC + b"5\n1\nab", LINK_MAGIC + b"-5\n1\nab\nC:\\a", LINK_MAGIC + b"\xff\xfe",
        LINK_MAGIC + b"5\n1\nab\nrelative.jpg", LINK_MAGIC + b"5\n1\nab\nC:\\a\0b",
        b"WZLINK/1\n5\nC:\\a"])
    def test_a_damaged_link_is_broken_and_raises_nothing_else(self, tmp_path, data):
        assert parse_link(data) is None
        assert not link_is_intact(data)
        cache = tmp_path / "x.wzmedia"
        cache.write_bytes(data)
        assert not is_usable_cache_file(str(cache))

    def test_a_path_outside_ascii_survives(self, tmp_path):
        target = str(tmp_path / "Músicas" / "ação.rar")
        assert parse_link(link_payload(SavedCopy(target, 3, 1, "ab"))).target == target


class TestIntact:
    def test_the_copy_in_place_is_intact(self, saved):
        assert link_is_intact(_payload(saved))

    def test_a_deleted_copy_breaks_the_link(self, saved):
        payload = _payload(saved)
        saved.unlink()
        assert not link_is_intact(payload)

    def test_a_replaced_copy_breaks_the_link(self, saved):
        payload = _payload(saved)
        saved.write_bytes(b"outro arquivo, outro tamanho")
        assert not link_is_intact(payload)


    def test_other_content_of_the_same_size_breaks_the_link(self, saved):
        """REGRESSION: message A read what was saved later over its copy."""
        payload = _payload(saved)
        date = saved.stat().st_mtime_ns
        saved.write_bytes(b"OUTRO DO RAR...")
        _set_date(saved, date + 5_000_000_000)
        assert not link_is_intact(payload)
        with pytest.raises(SavedCopyMissing):
            decrypt_bytes(payload, Fernet.generate_key())

    def test_a_copy_whose_date_alone_changed_is_still_the_copy(self, saved):
        payload = _payload(saved)
        _set_date(saved, 1_000_000_000_000_000_000)
        assert link_is_intact(payload)
        assert decrypt_bytes(payload, Fernet.generate_key()) == b"conteudo do rar"


class TestDecryptFollowsTheLink:
    def test_a_link_reads_the_saved_copy(self, tmp_path, saved):
        cache = _link_file(tmp_path, saved)
        assert decrypt_bytes(cache.read_bytes(), Fernet.generate_key()) == b"conteudo do rar"

    def test_a_broken_link_fails_like_a_missing_file(self, tmp_path, saved):
        cache = _link_file(tmp_path, saved)
        saved.unlink()
        with pytest.raises(FileNotFoundError):
            decrypt_bytes(cache.read_bytes(), Fernet.generate_key())
        assert issubclass(SavedCopyMissing, FileNotFoundError)

    def test_the_error_never_names_the_path(self, saved):
        """Readers log it, with its traceback."""
        import traceback
        payload = _payload(saved)
        saved.unlink()
        with pytest.raises(SavedCopyMissing) as caught:
            decrypt_bytes(payload, Fernet.generate_key())
        assert saved.name not in "".join(traceback.format_exception(caught.value))

    def test_an_encrypted_cache_file_still_decrypts(self):
        key = Fernet.generate_key()
        assert decrypt_bytes(encrypt(b"arquivo", key), key) == b"arquivo"


class TestTheCacheCheck:
    def test_an_intact_link_is_usable(self, tmp_path, saved):
        assert is_usable_cache_file(str(_link_file(tmp_path, saved)))

    def test_a_disk_unplugged_and_plugged_back(self, tmp_path, saved):
        """REGRESSION: the link was deleted while the disk was away, and an
        expired media could then never be opened again."""
        cache = _link_file(tmp_path, saved)
        away = saved.parent.rename(tmp_path / "fora")
        assert not is_usable_cache_file(str(cache))
        away.rename(saved.parent)
        assert is_usable_cache_file(str(cache))

    def test_the_saved_copy_is_never_touched(self, tmp_path, saved):
        cache = _link_file(tmp_path, saved)
        saved.write_bytes(b"trocado")
        is_usable_cache_file(str(cache))
        assert saved.read_bytes() == b"trocado"

    def test_a_large_encrypted_file_is_not_read(self, tmp_path, monkeypatch):
        big = tmp_path / "big.wzmedia"
        big.write_bytes(b"g" * (media_link.MAX_LINK_BYTES + 1))
        monkeypatch.setattr(media_link, "read_link_file", lambda path: pytest.fail("read"))
        assert is_usable_cache_file(str(big))


class TestLinking:
    def test_the_encrypted_copy_is_replaced(self, tmp_path, saved):
        cache = tmp_path / "3EB0.wzmedia"
        cache.write_bytes(b"gAAAAA" + b"x" * 5000)
        assert _link(cache, saved)
        assert cache.stat().st_size < 1000
        assert parse_link(cache.read_bytes()).target == os.path.abspath(str(saved))

    def test_a_missing_copy_leaves_the_cache_alone(self, tmp_path):
        cache = tmp_path / "3EB0.wzmedia"
        cache.write_bytes(b"token")
        assert not link_cache_to_saved_copy(str(cache), str(tmp_path / "nada.rar"), b"x", 1)
        assert cache.read_bytes() == b"token"

    def test_a_file_replaced_before_the_link_leaves_the_cache_alone(self, tmp_path):
        """Two saves to one path: the first must not link to the second's file."""
        cache, target = tmp_path / "3EB0.wzmedia", tmp_path / "foto.jpg"
        cache.write_bytes(b"token")
        written_at = write_file_atomically(str(target), b"primeira")
        target.write_bytes(b"segunda!")
        _set_date(target, written_at + 1_000_000)
        assert not link_cache_to_saved_copy(str(cache), str(target), b"primeira", written_at)
        assert cache.read_bytes() == b"token"


class TestTheSetting:
    def test_off_by_default(self):
        assert DEFAULT_SETTINGS["storage"]["use_saved_copy_as_cache"] is False
        assert not use_saved_copy_enabled(DEFAULT_SETTINGS)

    def test_on(self):
        assert use_saved_copy_enabled({"storage": {"use_saved_copy_as_cache": True}})

    @pytest.mark.parametrize("settings", [None, {}, {"storage": None}, {"storage": []}])
    def test_anything_unreadable_is_off(self, settings):
        assert not use_saved_copy_enabled(settings)


@pytest.mark.parametrize("marks, linkable", [
    ({}, True), ({"_local_pending": True}, False), ({"_send_failed": True}, False),
    ({"_imported_local": True}, False), ({"_local_id": "A1"}, False)])
def test_only_what_whatsapp_can_send_again_is_linked(marks, linkable):
    assert can_be_fetched_again({"key": {"id": "A1"}, **marks}) is linkable


def test_a_media_the_engine_said_is_gone_is_not_linked():
    media_failure.note("A9", {"code": "media_gone_from_phone"})
    try:
        assert not can_be_fetched_again({"key": {"id": "A9"}})
    finally:
        media_failure.failure_key({"key": {"id": "A9"}})


# ------------------------------------------------------------ Save As worker


class _FakeI18n:
    def t(self, key):
        return key


class _FakeMainWindow:
    def __init__(self, enabled):
        self.i18n = _FakeI18n()
        self.app_name = "WinZapp"
        self.key = Fernet.generate_key()
        self._wa_connected = True
        self.settings = {"storage": {"use_saved_copy_as_cache": enabled}}
        self.spoken = []

    def output(self, text, **kwargs):
        self.spoken.append(text)

    def download_media_bytes(self, msg):
        return b"conteudo do rar"

    def _find_api_ffmpeg(self):
        return "ffmpeg"


@pytest.fixture
def worker(tmp_path, monkeypatch):
    cache = tmp_path / "cache" / "3EB0C738487CFDF32AC1E9.wzmedia"
    cache.parent.mkdir()
    monkeypatch.setattr(media_files_module, "cached_media_path", lambda t, i: str(cache))
    monkeypatch.setattr(conversations_module.wx, "CallAfter", lambda fn, *a, **kw: None)

    def _run(enabled, save_path, as_mp3=False, msg_type="documentMessage", **marks):
        main_window = _FakeMainWindow(enabled)
        stub = types.SimpleNamespace(main_window=main_window)
        for name in ("_save_message_media", "_download_media_for_save", "_save_failure_text",
                 "_report_media_failure"):
            setattr(stub, name, types.MethodType(getattr(ConversationsPanel, name), stub))
        stub._on_media_saved_as = lambda msg: None
        msg = {"key": {"id": "3EB0C738487CFDF32AC1E9"}, "messageType": msg_type, **marks}
        stub._save_message_media(msg, str(save_path), as_mp3)
        return main_window

    return cache, _run


class TestSaveAsLinksTheCache:
    def test_on_the_cache_becomes_a_link_to_the_copy(self, tmp_path, worker):
        cache, run = worker
        target = tmp_path / "sounds.rar"

        main_window = run(True, target)

        assert parse_link(cache.read_bytes()).target == os.path.abspath(str(target))
        assert decrypt_bytes(cache.read_bytes(), main_window.key) == b"conteudo do rar"

    def test_on_an_existing_encrypted_copy_is_replaced(self, tmp_path, worker):
        cache, run = worker
        key_holder = run(False, tmp_path / "primeira.rar")  # nothing cached yet
        cache.write_bytes(encrypt(b"conteudo do rar", key_holder.key))

        # A second Save As of the same message, now with the option on.
        main_window = _FakeMainWindow(True)
        main_window.key = key_holder.key
        stub = types.SimpleNamespace(main_window=main_window, _on_media_saved_as=lambda m: None)
        for name in ("_save_message_media", "_download_media_for_save", "_save_failure_text",
                 "_report_media_failure"):
            setattr(stub, name, types.MethodType(getattr(ConversationsPanel, name), stub))
        target = tmp_path / "sounds.rar"
        stub._save_message_media({"key": {"id": "3EB0C738487CFDF32AC1E9"},
                                  "messageType": "documentMessage"}, str(target))

        assert target.read_bytes() == b"conteudo do rar"
        assert cache.read_bytes().startswith(LINK_MAGIC)

    def test_off_nothing_is_cached(self, tmp_path, worker):
        cache, run = worker
        run(False, tmp_path / "sounds.rar")
        assert not cache.exists()

    def test_an_mp3_export_is_never_linked(self, tmp_path, worker, monkeypatch):
        cache, run = worker

        def _export(ffmpeg, content, path):
            with open(path, "wb") as fh:
                fh.write(b"mp3")

        monkeypatch.setattr(media_files_module, "export_audio_as_mp3", _export)
        run(True, tmp_path / "audio.mp3", as_mp3=True, msg_type="audioMessage")
        assert not cache.exists()

    def test_an_imported_media_keeps_the_encrypted_copy(self, tmp_path, worker):
        cache, run = worker
        run(True, tmp_path / "sounds.rar", _imported_local=True)
        assert not cache.exists() and (tmp_path / "sounds.rar").exists()
