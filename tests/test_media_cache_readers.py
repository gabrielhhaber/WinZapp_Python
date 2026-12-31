"""Every reader of the media cache asks the same question before reading.

With Settings > Storage > "use the saved copy", a message's cache file may be a
link to the user's Save As copy (core/media_link.py); and a write that failed
long ago may have left an empty one. Readers that asked os.path.isfile() took
both for a downloaded file, skipped the download and failed, every time.

Each entry point is started here with a link whose copy is gone and with an
empty file: it must download, and then read what it downloaded. The voice
message player is in tests/test_audio_prepare.py.
"""

import os
import threading
import types

import pytest
from cryptography.fernet import Fernet

import app_paths
from core import forward_copy
from core.ai_media.errors import DescriptionError
from core.media_link import link_cache_to_saved_copy
from core.media_save import has_cache_entry, is_usable_cache_file, write_file_atomically
from core.transcription import errors, message_run
from core.utils import encrypt
from main_window import auto_transcription, message_actions
from main_window.message_rules import MediaExpiredError
from ui.conversation_panel import ai_actions, bulk_copy_files, media_files

KEY = Fernet.generate_key()
FETCHED = b"baixado de novo"
MSG_ID = "3EB0A1"


def _broken_link(cache, folder):
    copy = folder / "salvo.jpg"
    written_at = write_file_atomically(str(copy), b"copia salva")
    assert link_cache_to_saved_copy(str(cache), str(copy), b"copia salva", written_at)
    copy.unlink()


@pytest.fixture(params=["broken link", "empty file"])
def stale(request, tmp_path, monkeypatch):
    """The cache file of a message, there but not readable."""
    monkeypatch.setattr(app_paths, "data_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    for module in (media_files, message_actions):
        monkeypatch.setattr(module, "data_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    cache = tmp_path / "media" / f"{MSG_ID}.wzmedia"
    cache.parent.mkdir()
    if request.param == "empty file":
        cache.write_bytes(b"")
    else:
        _broken_link(cache, tmp_path)
    return cache


class _Main:
    def is_media_cleaned(self, msg_id):
        return False

    def __init__(self, cache):
        self.key = KEY
        self.cache = cache
        self.fetched = 0
        self._wa_connected = True
        self.settings = {}
        self.app_name = "WinZapp"
        self.i18n = types.SimpleNamespace(t=lambda key: key)

    def output(self, *args, **kwargs):
        pass

    def handle_media_message(self, msg, **kwargs):
        self.fetched += 1
        self.cache.write_bytes(encrypt(FETCHED, KEY))
        return True


def _msg(kind="imageMessage"):
    return {"key": {"id": MSG_ID, "remoteJid": "x"}, "messageType": kind,
            "message": {kind: {"mimetype": "image/jpeg"}}}


def test_the_viewer(stale, monkeypatch):
    main_window = _Main(stale)
    items = []

    class _Dialog:
        def __init__(self, parent, window, entries, **kwargs):
            items.extend(entries)

        def ShowModal(self):
            pass

        def Destroy(self):
            pass

    monkeypatch.setattr(media_files, "MediaViewerDialog", _Dialog)
    monkeypatch.setattr(media_files.wx, "CallAfter", lambda fn, *a, **kw: None)
    panel = types.SimpleNamespace(main_window=main_window,
                                  _resolve_media_filename=lambda msg: "foto.jpg")
    media_files.MediaFilesMixin.open_media_viewer_for_message(panel, _msg())

    assert items[0]["loader"]() == FETCHED
    assert main_window.fetched == 1


def test_copying_several_files(stale, tmp_path, monkeypatch):
    main_window = _Main(stale)
    done = []
    folder = tmp_path / "copia"
    folder.mkdir()
    monkeypatch.setattr(bulk_copy_files, "make_copy_folder", lambda: str(folder))
    monkeypatch.setattr(bulk_copy_files, "cached_media_path", lambda kind, mid: str(stale))
    monkeypatch.setattr(bulk_copy_files.wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))
    panel = types.SimpleNamespace(
        main_window=main_window, _resolve_media_filename=lambda msg: "foto.jpg",
        _finish_bulk_copy=lambda paths, text, failed: done.append((paths, failed)))
    for name in ("_download_media_to_disk", "_attempt_media_download"):
        setattr(panel, name, types.MethodType(getattr(media_files.MediaFilesMixin, name), panel))
    bulk_copy_files.BulkCopyFilesMixin._stage_files_for_bulk_copy(panel, "", [_msg()])

    (paths, failed), = done
    assert failed == 0 and (folder / "foto.jpg").read_bytes() == FETCHED
    assert main_window.fetched == 1


def test_the_ai_window(stale):
    main_window = _Main(stale)
    panel = types.SimpleNamespace(main_window=main_window)
    loader = ai_actions.AIActionsMixin._ai_loader(panel, _msg(), "image", str(stale), KEY)

    assert loader(types.SimpleNamespace(check=lambda: None)) == FETCHED
    assert main_window.fetched == 1


def _transcription(fetch):
    return types.SimpleNamespace(
        _msg=_msg("audioMessage"), _is_online=lambda: True, _check_cancel=lambda: None,
        _enter=lambda phase: None, _fetch_media=fetch, media_status=None)


def test_a_transcription(stale):
    main_window = _Main(stale)
    run = _transcription(lambda msg, path: main_window.handle_media_message(msg))
    message_run.MessageTranscription._ensure_media(run, str(stale))

    assert run.media_status == message_run.MEDIA_PRESENT and main_window.fetched == 1


def test_a_transcription_whose_download_brings_nothing(stale):
    run = _transcription(lambda msg, path: True)
    with pytest.raises(errors.TranscriptionError):
        message_run.MessageTranscription._ensure_media(run, str(stale))
    assert run.media_status == message_run.MEDIA_FAILED


def test_an_automatic_transcription(stale, monkeypatch):
    main_window = _Main(stale)
    monkeypatch.setattr(auto_transcription, "auto_download_enabled", lambda settings: False)
    fetch = auto_transcription.AutoTranscriptionMixin._auto_fetch_media

    assert fetch(main_window, _msg(), str(stale)) is True
    assert main_window.fetched == 1
    main_window.handle_media_message = lambda msg: False
    stale.write_bytes(b"")
    assert fetch(main_window, _msg(), str(stale)) is False


def test_forwarding_with_a_caption(stale):
    main_window = _Main(stale)
    sent = []

    def send(jid, path, kind, **kwargs):
        with open(path, "rb") as fh:
            sent.append(fh.read())
        return True

    main_window.send_media_attachment = send
    forward = message_actions.MessageActionsMixin.resend_media_message_with_caption

    assert forward(main_window, _msg(), "y") is True
    assert sent == [FETCHED] and main_window.fetched == 1


def test_forwarding_with_a_caption_a_file_that_expired_is_a_failure(stale):
    """The exception ended the whole batch in silence."""
    main_window = _Main(stale)

    def expired(msg):
        raise MediaExpiredError(410)

    main_window.handle_media_message = expired
    forward = message_actions.MessageActionsMixin.resend_media_message_with_caption
    assert forward(main_window, _msg(), "y") is False


def test_a_forward_that_fails_leaves_no_decrypted_copy(stale, tmp_path):
    main_window = _Main(stale)
    seen = []

    def send(jid, path, kind, **kwargs):
        seen.append(path)
        raise RuntimeError("refused")

    main_window.send_media_attachment = send
    forward = message_actions.MessageActionsMixin.resend_media_message_with_caption
    assert forward(main_window, _msg(), "y") is False
    assert seen and not os.path.exists(seen[0])


def test_forwarding_offers_no_copy_it_cannot_read(stale, monkeypatch):
    monkeypatch.setattr(forward_copy, "stored_path", lambda msg, kind: str(stale))
    assert forward_copy.copy_path(_msg()) == ""


# ------------------------------------------------ a size limit sees the copy


@pytest.fixture
def linked(tmp_path):
    """An intact link to a copy of 5000 bytes."""
    copy, cache = tmp_path / "grande.bin", tmp_path / "grande.wzmedia"
    content = b"g" * 5000
    assert link_cache_to_saved_copy(
        str(cache), str(copy), content, write_file_atomically(str(copy), content))
    return cache


def test_the_ai_refuses_a_linked_file_over_its_limit(linked, monkeypatch):
    monkeypatch.setitem(ai_actions.MAX_SOURCE_BYTES, "image", 4999)
    monkeypatch.setattr(ai_actions, "decrypt_bytes", lambda *a: pytest.fail("read whole"))
    panel = types.SimpleNamespace(main_window=_Main(linked))
    loader = ai_actions.AIActionsMixin._ai_loader(panel, _msg(), "image", str(linked), KEY)
    with pytest.raises(DescriptionError):
        loader(types.SimpleNamespace(check=lambda: None))


@pytest.mark.parametrize("limit, offered", [(4999, False), (5000, True)])
def test_a_forward_offers_a_linked_file_by_its_size(linked, monkeypatch, limit, offered):
    monkeypatch.setattr(forward_copy, "stored_path", lambda msg, kind: str(linked))
    monkeypatch.setattr(forward_copy, "MAX_BYTES", limit)
    assert bool(forward_copy.copy_path(_msg())) is offered


# ------------------------------------------------------ the window's question


def test_the_windows_thread_never_asks_for_the_copy(tmp_path, monkeypatch):
    """A copy on a network disk that is off takes some twenty seconds to fail."""
    cache = tmp_path / "a.msv"
    _broken_link(cache, tmp_path)
    from core import media_link
    monkeypatch.setattr(media_link, "link_is_intact", lambda data: pytest.fail("asked"))
    assert has_cache_entry(str(cache))
    cache.write_bytes(b"")
    assert not has_cache_entry(str(cache))
    assert not has_cache_entry(str(tmp_path / "nada.msv"))


# ------------------------------------------------------------------- writing


def test_a_file_of_the_users_called_part_survives(tmp_path):
    mine = tmp_path / "filme.mp4.part"
    mine.write_bytes(b"download do navegador")
    write_file_atomically(str(tmp_path / "filme.mp4"), b"filme")
    assert mine.read_bytes() == b"download do navegador"


def test_the_longest_file_name_can_be_written(tmp_path):
    name = "n" * (255 - len(".mp4")) + ".mp4"
    target = "\\\\?\\" + str(tmp_path / name) if app_paths.os.name == "nt" else str(tmp_path / name)
    write_file_atomically(target, b"filme")
    with open(target, "rb") as fh:
        assert fh.read() == b"filme"


def test_two_writers_of_one_path_both_succeed(tmp_path):
    target = tmp_path / "a.bin"
    contents = [bytes([65 + n]) * 200_000 for n in range(4)]
    failures = []
    gate = threading.Barrier(len(contents))

    def write(data):
        gate.wait(10)
        try:
            write_file_atomically(str(target), data)
        except OSError as exc:
            failures.append(exc)

    threads = [threading.Thread(target=write, args=(data,)) for data in contents]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert failures == []
    assert target.read_bytes() in contents
    assert [p.name for p in tmp_path.iterdir()] == ["a.bin"]


def test_a_rename_refused_for_a_moment_is_tried_again(tmp_path, monkeypatch):
    from core import media_save
    real, refusals = media_save.os.replace, [1, 1]

    def replace(src, dst):
        if refusals:
            refusals.pop()
            raise PermissionError(13, "in use")
        real(src, dst)

    monkeypatch.setattr(media_save.os, "replace", replace)
    monkeypatch.setattr(media_save.time, "sleep", lambda seconds: None)
    write_file_atomically(str(tmp_path / "a.bin"), b"a")
    assert (tmp_path / "a.bin").read_bytes() == b"a"


def test_what_a_killed_write_left_is_swept_from_the_cache(tmp_path):
    import os
    from core.media_save import sweep_partial_files
    old, recent = tmp_path / "wz00ab12.tmp", tmp_path / "wz00ab13.tmp"
    media, other = tmp_path / "3EB0.wzmedia", tmp_path / "wznotes.tmp"
    for path in (old, recent, media, other):
        path.write_bytes(b"x")
    for path in (old, media, other):
        os.utime(path, (1000, 1000))
    removed = sweep_partial_files([str(tmp_path), str(tmp_path / "nada")])
    assert removed == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "3EB0.wzmedia", "wz00ab13.tmp", "wznotes.tmp"]


def test_the_question_of_the_readers(stale):
    assert not is_usable_cache_file(str(stale))
