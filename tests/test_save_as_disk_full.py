"""Save As writes where the user chose, and says so when it cannot.

Reported live (2026-12-21): a 424 MB document in a group, saved with
Ctrl+Shift+S to D:\\, never arrived. The download finished (292 s), then
handle_media_message() wrote an encrypted copy into the media cache on C:,
which had 245 MB free. The write failed, _save_message_media() swallowed the
exception with a bare ``return`` (the user heard "baixando..." and nothing
else), and the cache kept a 0-byte .wzmedia that every later attempt took for
"already downloaded".

ConversationsPanel and MainWindow cannot be built without a wx.App, so the
methods are called unbound on plain stubs, as tests/test_media_missing_after_download.py
does.
"""

import errno
import os
import sys
import types

import pytest

import ui.conversations as conversations_module
import ui.conversation_panel.media_files as media_files_module
from core import media_save
from core.media_save import (
    drive_label,
    is_disk_full,
    is_usable_cache_file,
    write_file_atomically,
)
from main_window import media as media_module
from main_window.media import MediaMixin
from ui.conversations import ConversationsPanel


def _disk_full():
    return OSError(errno.ENOSPC, "No space left on device")


# ---------------------------------------------------------------- pure logic


class TestIsDiskFull:
    def test_enospc_is_disk_full(self):
        assert is_disk_full(_disk_full())

    @pytest.mark.parametrize("winerror", [39, 112])
    def test_the_windows_codes_are_disk_full(self, winerror):
        exc = OSError(0, "disk full")
        exc.winerror = winerror
        assert is_disk_full(exc)

    def test_a_permission_error_is_not(self):
        assert not is_disk_full(PermissionError(errno.EACCES, "denied"))

    def test_a_memory_error_is_not(self):
        assert not is_disk_full(MemoryError())


class TestWriteFileAtomically:
    def test_writes_the_file(self, tmp_path):
        target = tmp_path / "sounds.rar"
        write_file_atomically(str(target), b"conteudo")
        assert target.read_bytes() == b"conteudo"
        assert [p.name for p in tmp_path.iterdir()] == ["sounds.rar"]

    def test_a_failed_write_leaves_nothing_behind(self, tmp_path, monkeypatch):
        target = tmp_path / "sounds.rar"

        def _replace(src, dst):
            raise _disk_full()

        monkeypatch.setattr(media_save.os, "replace", _replace)
        with pytest.raises(OSError):
            write_file_atomically(str(target), b"conteudo")
        assert list(tmp_path.iterdir()) == []

    def test_a_failed_write_keeps_the_file_it_was_replacing(self, tmp_path):
        target = tmp_path / "sounds.rar"
        target.write_bytes(b"antigo")
        with pytest.raises(TypeError):
            write_file_atomically(str(target), "not bytes")
        assert target.read_bytes() == b"antigo"
        assert [p.name for p in tmp_path.iterdir()] == ["sounds.rar"]


class TestIsUsableCacheFile:
    def test_a_missing_file_is_not(self, tmp_path):
        assert not is_usable_cache_file(str(tmp_path / "x.wzmedia"))

    def test_an_empty_file_is_not_and_is_removed(self, tmp_path):
        path = tmp_path / "x.wzmedia"
        path.write_bytes(b"")
        assert not is_usable_cache_file(str(path))
        assert not path.exists()

    def test_a_file_with_content_is(self, tmp_path):
        path = tmp_path / "x.wzmedia"
        path.write_bytes(b"token")
        assert is_usable_cache_file(str(path))


@pytest.mark.skipif(sys.platform != "win32", reason="drive letters are Windows-only")
def test_drive_label_names_the_drive():
    assert drive_label("D:\\pasta\\sounds.rar") == "D:\\"


# ------------------------------------------------------------ Save As worker


class _FakeI18n:
    def t(self, key):
        return key


class _FakeMainWindow:
    def __init__(self, content=b"arquivo", connected=True):
        self.i18n = _FakeI18n()
        self.app_name = "WinZapp"
        self.key = b"chave"
        self._wa_connected = connected
        self.spoken = []
        self._content = content
        self.downloads = []
        self.cache_downloads = []

    def output(self, text, **kwargs):
        self.spoken.append(text)

    def download_media_bytes(self, msg):
        self.downloads.append(msg)
        if isinstance(self._content, BaseException):
            raise self._content
        return self._content

    # Save As must never go through the cache writers any more.
    def handle_media_message(self, msg, **kwargs):
        self.cache_downloads.append(msg)

    def handle_audio_message(self, msg, **kwargs):
        self.cache_downloads.append(msg)


@pytest.fixture
def ui_calls(monkeypatch):
    """Run wx.CallAfter inline and collect the message boxes it would show."""
    boxes = []

    def _call_after(fn, *args, **kwargs):
        if fn is conversations_module.wx.MessageBox:
            boxes.append(args[0])
            return
        fn(*args, **kwargs)

    monkeypatch.setattr(conversations_module.wx, "CallAfter", _call_after)
    return boxes


@pytest.fixture
def cache_path(tmp_path, monkeypatch):
    path = tmp_path / "cache" / "3EB0C738487CFDF32AC1E9.wzmedia"
    path.parent.mkdir()
    monkeypatch.setattr(media_files_module, "cached_media_path", lambda t, i: str(path))
    monkeypatch.setattr(media_files_module, "decrypt_bytes", lambda data, key: b"decifrado:" + data)
    return path


def _stub(main_window):
    stub = types.SimpleNamespace(main_window=main_window, saved=[])
    for name in ("_save_message_media", "_download_media_for_save", "_save_failure_text",
                 "_report_media_failure"):
        setattr(stub, name, types.MethodType(getattr(ConversationsPanel, name), stub))
    stub._on_media_saved_as = lambda msg: stub.saved.append(msg)
    return stub


def _msg():
    return {"key": {"id": "3EB0C738487CFDF32AC1E9"}, "messageType": "documentMessage"}


class TestSaveAsDownloadsStraightToTheChosenPlace:
    def test_the_file_lands_where_the_user_chose(self, tmp_path, cache_path, ui_calls):
        main_window = _FakeMainWindow(content=b"rar")
        target = tmp_path / "D" / "sounds.rar"
        target.parent.mkdir()

        _stub(main_window)._save_message_media(_msg(), str(target))

        assert target.read_bytes() == b"rar"
        assert ui_calls == []

    def test_nothing_is_written_to_the_cache(self, tmp_path, cache_path, ui_calls):
        main_window = _FakeMainWindow(content=b"rar")

        _stub(main_window)._save_message_media(_msg(), str(tmp_path / "sounds.rar"))

        assert main_window.cache_downloads == []
        assert list(cache_path.parent.iterdir()) == []

    def test_an_empty_cache_file_is_not_taken_for_the_file(self, tmp_path, cache_path, ui_calls):
        cache_path.write_bytes(b"")
        main_window = _FakeMainWindow(content=b"rar")
        target = tmp_path / "sounds.rar"

        _stub(main_window)._save_message_media(_msg(), str(target))

        assert len(main_window.downloads) == 1
        assert target.read_bytes() == b"rar"
        assert not cache_path.exists()

    def test_a_cached_file_is_used_without_downloading(self, tmp_path, cache_path, ui_calls):
        cache_path.write_bytes(b"token")
        main_window = _FakeMainWindow()
        target = tmp_path / "sounds.rar"

        _stub(main_window)._save_message_media(_msg(), str(target))

        assert main_window.downloads == []
        assert target.read_bytes() == b"decifrado:token"

    def test_show_in_folder_learns_the_saved_copy(self, tmp_path, cache_path, ui_calls):
        stub = _stub(_FakeMainWindow())
        target = tmp_path / "sounds.rar"

        stub._save_message_media(_msg(), str(target))

        assert stub.saved[0]["_saved_media_path"] == os.path.abspath(str(target))


class TestTheUserIsTold:
    def test_a_download_that_raises_is_reported(self, tmp_path, cache_path, ui_calls):
        # Was a bare `return`: "baixando..." and then silence.
        main_window = _FakeMainWindow(content=RuntimeError("connection reset"))

        _stub(main_window)._save_message_media(_msg(), str(tmp_path / "sounds.rar"))

        assert len(ui_calls) == 1
        assert ui_calls[0].startswith("media_download_failed")

    def test_an_empty_download_is_reported(self, tmp_path, cache_path, ui_calls):
        main_window = _FakeMainWindow(content=b"")

        _stub(main_window)._save_message_media(_msg(), str(tmp_path / "sounds.rar"))

        assert len(ui_calls) == 1

    def test_a_full_disk_is_named(self, tmp_path, cache_path, ui_calls, monkeypatch):
        def _full(path, data, **kwargs):
            raise _disk_full()

        monkeypatch.setattr(media_files_module, "write_file_atomically", _full)
        stub = _stub(_FakeMainWindow())

        stub._save_message_media(_msg(), str(tmp_path / "sounds.rar"))

        assert ui_calls == ["save_as_disk_full"]
        assert stub.saved == []

    def test_any_other_write_failure_is_a_sentence_not_a_python_error(
        self, tmp_path, cache_path, ui_calls, monkeypatch
    ):
        def _denied(path, data, **kwargs):
            raise PermissionError(errno.EACCES, "Permission denied", path)

        monkeypatch.setattr(media_files_module, "write_file_atomically", _denied)

        _stub(_FakeMainWindow())._save_message_media(_msg(), str(tmp_path / "sounds.rar"))

        assert ui_calls == ["save_as_write_failed"]

    def test_an_mp3_export_out_of_room_names_the_temporary_folders_disk(self, monkeypatch):
        monkeypatch.setattr(media_files_module.tempfile, "gettempdir", lambda: "T:\\tmp")
        monkeypatch.setattr(media_files_module, "drive_label", lambda path: path)
        stub = _stub(_FakeMainWindow())
        stub.main_window.i18n = types.SimpleNamespace(
            t=lambda key: "{drive}" if key == "save_as_disk_full" else key)
        assert stub._save_failure_text(_disk_full(), "D:\\a.mp3", True) == "T:\\tmp"
        assert stub._save_failure_text(_disk_full(), "D:\\a.ogg", False) == "D:\\a.ogg"

    def test_offline_says_so_without_an_error_box(self, tmp_path, cache_path, ui_calls):
        main_window = _FakeMainWindow(connected=False)

        _stub(main_window)._save_message_media(_msg(), str(tmp_path / "sounds.rar"))

        assert main_window.spoken == ["media_download_offline"]
        assert main_window.downloads == []
        assert ui_calls == []


# ------------------------------------------------------------ cache writers


class _CacheStub:
    handle_media_message = MediaMixin.handle_media_message
    save_audio_locally = MediaMixin.save_audio_locally

    def __init__(self, content=b"arquivo"):
        self.key = b"chave"
        self._wa_connected = True
        self._content = content
        self.fetches = 0

    def is_media_cleaned(self, msg_id):
        return False

    def fetch_media_bytes(self, msg, **kwargs):
        self.fetches += 1
        return self._content

    def _maybe_probe_video_duration(self, msg, content):
        pass


@pytest.fixture
def cache_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(media_module, "data_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    monkeypatch.setattr(media_module, "encrypt", lambda data, key: b"token:" + data)
    (tmp_path / "media").mkdir()
    (tmp_path / "voice_messages").mkdir()
    return tmp_path


class TestTheCacheNeverKeepsABrokenFile:
    def test_a_full_disk_leaves_no_empty_wzmedia(self, cache_dir, monkeypatch):
        def _replace(src, dst):
            raise _disk_full()

        monkeypatch.setattr(media_save.os, "replace", _replace)

        with pytest.raises(OSError):
            _CacheStub().handle_media_message(_msg())

        assert list((cache_dir / "media").iterdir()) == []

    def test_an_empty_wzmedia_is_downloaded_again(self, cache_dir):
        broken = cache_dir / "media" / "3EB0C738487CFDF32AC1E9.wzmedia"
        broken.write_bytes(b"")
        stub = _CacheStub(content=b"rar")

        assert stub.handle_media_message(_msg()) is True
        assert stub.fetches == 1
        assert broken.read_bytes() == b"token:rar"

    def test_a_voice_message_that_cannot_be_written_leaves_no_empty_msv(
        self, cache_dir, monkeypatch
    ):
        def _replace(src, dst):
            raise _disk_full()

        monkeypatch.setattr(media_save.os, "replace", _replace)
        msg = {"key": {"id": "AUDIO1"}, "messageType": "audioMessage"}

        assert _CacheStub().save_audio_locally(msg, b"ogg") is False
        assert list((cache_dir / "voice_messages").iterdir()) == []
