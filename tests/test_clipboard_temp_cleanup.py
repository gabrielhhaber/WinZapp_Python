"""Stale decrypted copies staged for the clipboard and pasted images.

The clipboard may still point at a staged copy, so the sweep removes one only
when the clipboard is known not to name it and it is a week old.
"""

import os
import types

import pytest

from core import clipboard_files
from core.clipboard_files import COPY_PREFIX, LEGACY_COPY_PREFIX, PASTE_PREFIX
from core.transcription import temp_sweep
from ui.conversation_panel.attachments import AttachmentsMixin

NOW = 10_000_000.0
WEEK = 7 * 24 * 3600


def _make(root, name, age, directory=False):
    path = root / name
    if directory:
        path.mkdir()
        (path / "report.pdf").write_text("secret")
    else:
        path.write_text("secret")
    stamp = NOW - age
    os.utime(path, (stamp, stamp))
    return path


def _sweep(root, clipboard):
    return temp_sweep.sweep_stale_temporaries(str(root), now=NOW, clipboard_paths=clipboard)


class TestCopyFolders:
    def test_an_old_copy_folder_the_clipboard_does_not_name_goes(self, tmp_path):
        old = _make(tmp_path, COPY_PREFIX + "abc", WEEK + 60, directory=True)
        assert _sweep(tmp_path, set()) == 1
        assert not old.exists()

    def test_the_legacy_name_is_swept_too(self, tmp_path):
        old = _make(tmp_path, LEGACY_COPY_PREFIX + "abc", WEEK + 60, directory=True)
        assert _sweep(tmp_path, set()) == 1
        assert not old.exists()

    def test_a_folder_the_clipboard_still_names_stays_however_old(self, tmp_path):
        old = _make(tmp_path, COPY_PREFIX + "abc", WEEK * 5, directory=True)
        on_clipboard = {os.path.normcase(os.path.abspath(old / "report.pdf"))}
        assert _sweep(tmp_path, on_clipboard) == 0
        assert old.exists()

    def test_an_unreadable_clipboard_leaves_every_copy_folder(self, tmp_path):
        old = _make(tmp_path, COPY_PREFIX + "abc", WEEK * 5, directory=True)
        assert _sweep(tmp_path, None) == 0
        assert old.exists()

    def test_the_default_is_not_to_delete_copy_folders(self, tmp_path):
        old = _make(tmp_path, COPY_PREFIX + "abc", WEEK * 5, directory=True)
        assert temp_sweep.sweep_stale_temporaries(str(tmp_path), now=NOW) == 0
        assert old.exists()

    def test_a_copy_folder_younger_than_a_week_stays(self, tmp_path):
        recent = _make(tmp_path, COPY_PREFIX + "abc", 3 * 24 * 3600, directory=True)
        assert _sweep(tmp_path, set()) == 0
        assert recent.exists()

    def test_a_sibling_folder_with_the_same_start_is_not_taken_for_the_named_one(self, tmp_path):
        named = _make(tmp_path, COPY_PREFIX + "abc", WEEK * 5, directory=True)
        other = _make(tmp_path, COPY_PREFIX + "abcdef", WEEK * 5, directory=True)
        on_clipboard = {os.path.normcase(os.path.abspath(named / "report.pdf"))}
        assert _sweep(tmp_path, on_clipboard) == 1
        assert named.exists() and not other.exists()

    def test_other_programs_folders_are_never_touched(self, tmp_path):
        theirs = _make(tmp_path, "copy_of_something", WEEK * 5, directory=True)
        theirs2 = _make(tmp_path, "wz_other_", WEEK * 5, directory=True)
        assert _sweep(tmp_path, set()) == 0
        assert theirs.exists() and theirs2.exists()


class TestTheClipboardIsReadOnlyWhenNeeded:
    def test_a_start_with_nothing_old_to_clean_never_reads_it(self, tmp_path):
        _make(tmp_path, COPY_PREFIX + "abc", 3600, directory=True)      # too young
        _make(tmp_path, "winzapp-audio-x.ogg", 200000)                  # not a copy folder
        asked = []
        temp_sweep.sweep_stale_temporaries(
            str(tmp_path), now=NOW, clipboard_paths=lambda: asked.append(1) or set())
        assert asked == []

    def test_it_is_read_once_however_many_old_folders_there_are(self, tmp_path):
        for name in ("a", "b", "c"):
            _make(tmp_path, COPY_PREFIX + name, WEEK * 2, directory=True)
        asked = []
        removed = temp_sweep.sweep_stale_temporaries(
            str(tmp_path), now=NOW, clipboard_paths=lambda: asked.append(1) or set())
        assert asked == [1] and removed == 3

    def test_a_reader_that_cannot_answer_protects_every_old_folder(self, tmp_path):
        old = _make(tmp_path, COPY_PREFIX + "abc", WEEK * 2, directory=True)
        assert temp_sweep.sweep_stale_temporaries(
            str(tmp_path), now=NOW, clipboard_paths=lambda: None) == 0
        assert old.exists()


class TestPastedImages:
    def test_an_old_pasted_image_goes(self, tmp_path):
        old = _make(tmp_path, PASTE_PREFIX + "abc.png", WEEK + 60)
        assert _sweep(tmp_path, set()) == 1
        assert not old.exists()

    def test_a_pasted_image_of_this_week_stays_for_a_draft_that_waits(self, tmp_path):
        recent = _make(tmp_path, PASTE_PREFIX + "abc.png", 2 * 24 * 3600)
        assert _sweep(tmp_path, set()) == 0
        assert recent.exists()

    def test_an_image_pasted_before_the_prefix_existed_is_not_guessed_at(self, tmp_path):
        anonymous = _make(tmp_path, "tmpab12cd34.png", WEEK * 9)
        assert _sweep(tmp_path, set()) == 0
        assert anonymous.exists()

    def test_only_a_staged_paste_in_the_temp_folder_counts_as_one(self, tmp_path):
        mine = tmp_path / (PASTE_PREFIX + "abc.png")
        assert clipboard_files.is_pasted_image_file(str(mine), temp_dir=str(tmp_path))
        elsewhere = tmp_path / "sub" / (PASTE_PREFIX + "abc.png")
        assert not clipboard_files.is_pasted_image_file(str(elsewhere), temp_dir=str(tmp_path))
        assert not clipboard_files.is_pasted_image_file(
            str(tmp_path / "photo.png"), temp_dir=str(tmp_path))
        assert not clipboard_files.is_pasted_image_file(None)


class _FakeClipboard:
    def __init__(self, names=(), can_open=True, boom=False):
        self.names, self.can_open, self.boom = list(names), can_open, boom
        self.closed = 0

    def Open(self):
        if self.boom:
            raise RuntimeError("clipboard exploded")
        return self.can_open

    def Close(self):
        self.closed += 1

    def IsSupported(self, _fmt):
        return bool(self.names)

    def GetData(self, data):
        data.names = self.names
        return True


class _FileData:
    def __init__(self):
        self.names = []

    def GetFilenames(self):
        return self.names


def _wx(clipboard):
    return types.SimpleNamespace(TheClipboard=clipboard, DF_FILENAME=1,
                                 DataFormat=lambda value: value, FileDataObject=_FileData)


class TestReadingTheClipboard:
    def test_names_are_normalised_and_the_clipboard_is_closed(self, tmp_path):
        clip = _FakeClipboard([str(tmp_path / "A" / "x.pdf")])
        got = clipboard_files.files_on_clipboard(_wx(clip))
        assert got == {os.path.normcase(os.path.abspath(tmp_path / "A" / "x.pdf"))}
        assert clip.closed == 1

    def test_an_empty_clipboard_is_known_to_name_nothing(self):
        assert clipboard_files.files_on_clipboard(_wx(_FakeClipboard())) == set()

    def test_a_clipboard_held_by_another_program_is_unknown(self):
        assert clipboard_files.files_on_clipboard(_wx(_FakeClipboard(can_open=False))) is None

    def test_an_error_is_unknown_not_empty(self):
        assert clipboard_files.files_on_clipboard(_wx(_FakeClipboard(boom=True))) is None


class TestDiscardingAPastedImage:
    def _stub(self):
        stub = types.SimpleNamespace(
            _staged_attachments=[], hidden=0, rebuilt=0)
        stub._hide_attachment_panel = lambda: setattr(stub, "hidden", stub.hidden + 1)
        stub._rebuild_attachment_list = lambda: setattr(stub, "rebuilt", stub.rebuilt + 1)
        return stub

    def test_removing_a_pasted_image_deletes_its_copy(self, tmp_path, monkeypatch):
        monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))
        pasted = tmp_path / (PASTE_PREFIX + "abc.png")
        pasted.write_bytes(b"png")
        stub = self._stub()
        stub._staged_attachments = [{"path": str(pasted), "media_type": "image"}]
        AttachmentsMixin._on_remove_attachment(stub, 0)
        assert not pasted.exists() and stub.hidden == 1

    def test_removing_a_file_the_user_picked_never_deletes_it(self, tmp_path, monkeypatch):
        monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))
        theirs = tmp_path / "holiday.png"
        theirs.write_bytes(b"png")
        keep = tmp_path / "other.pdf"
        stub = self._stub()
        stub._staged_attachments = [{"path": str(theirs), "media_type": "image"},
                                    {"path": str(keep), "media_type": "document"}]
        AttachmentsMixin._on_remove_attachment(stub, 0)
        assert theirs.exists() and stub.rebuilt == 1

    def test_a_pasted_image_already_gone_is_not_an_error(self, tmp_path, monkeypatch):
        monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))
        stub = self._stub()
        stub._staged_attachments = [{"path": str(tmp_path / (PASTE_PREFIX + "x.png")),
                                     "media_type": "image"}]
        AttachmentsMixin._on_remove_attachment(stub, 0)
        assert stub._staged_attachments == []


class TestTheStagingSitesProduceWhatTheSweepRemoves:
    def test_a_copy_folder_is_private_unique_and_swept_when_old(self, tmp_path, monkeypatch):
        monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
        first, second = clipboard_files.make_copy_folder(), clipboard_files.make_copy_folder()
        assert first != second                       # copying twice never reuses a folder
        for folder in (first, second):
            assert os.path.dirname(folder) == str(tmp_path)
            assert os.path.basename(folder).startswith(COPY_PREFIX)
            stamp = NOW - WEEK - 60
            os.utime(folder, (stamp, stamp))
        assert _sweep(tmp_path, set()) == 2
        assert not os.path.exists(first) and not os.path.exists(second)

    def test_the_older_of_two_copies_goes_and_the_one_on_the_clipboard_stays(self, tmp_path, monkeypatch):
        monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
        old, current = clipboard_files.make_copy_folder(), clipboard_files.make_copy_folder()
        stamp = NOW - 3 * WEEK
        for folder in (old, current):
            os.utime(folder, (stamp, stamp))
        assert _sweep(tmp_path, {os.path.normcase(os.path.abspath(current))}) == 1
        assert not os.path.exists(old) and os.path.exists(current)

    def test_a_saved_paste_is_a_png_the_sweep_and_the_discard_recognise(self, tmp_path, monkeypatch):
        monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

        class _Bitmap:
            def SaveFile(self, name, kind):
                with open(name, "wb") as fh:
                    fh.write(b"png" + str(kind).encode())
                return True
        path = clipboard_files.save_pasted_image(_Bitmap(), 7)
        assert os.path.exists(path) and clipboard_files.is_pasted_image_file(path, str(tmp_path))
        stamp = NOW - WEEK - 60
        os.utime(path, (stamp, stamp))
        assert _sweep(tmp_path, set()) == 1 and not os.path.exists(path)

    def test_an_image_that_cannot_be_saved_leaves_no_file_behind(self, tmp_path, monkeypatch):
        monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

        class _Broken:
            def SaveFile(self, name, kind):
                return False
        assert clipboard_files.save_pasted_image(_Broken(), 7) is None
        assert list(tmp_path.iterdir()) == []

    def test_a_save_that_raises_is_not_hidden_and_leaves_no_file(self, tmp_path, monkeypatch):
        monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

        class _Raises:
            def SaveFile(self, name, kind):
                raise RuntimeError("disk full")
        with pytest.raises(RuntimeError):
            clipboard_files.save_pasted_image(_Raises(), 7)
        assert list(tmp_path.iterdir()) == []             # and no empty file is left behind


class TestTheStartupSweepReadsTheClipboardOnlyWhenNeeded:
    def test_it_hands_the_sweep_the_clipboard_reader_and_keeps_what_it_names(self, tmp_path, monkeypatch):
        folder = _make(tmp_path, COPY_PREFIX + "keep", WEEK + 3600, directory=True)
        other = _make(tmp_path, COPY_PREFIX + "gone", WEEK + 3600, directory=True)
        reads = []
        monkeypatch.setattr(clipboard_files, "files_on_clipboard",
                            lambda: reads.append(1) or {os.path.normcase(os.path.abspath(folder / "report.pdf"))})
        monkeypatch.setattr(temp_sweep.time, "time", lambda: NOW)
        assert temp_sweep.sweep_at_startup(temp_dir=str(tmp_path)) == 1
        assert reads == [1] and folder.exists() and not other.exists()

    def test_nothing_old_means_the_clipboard_is_never_touched(self, tmp_path, monkeypatch):
        _make(tmp_path, COPY_PREFIX + "new", 60, directory=True)
        monkeypatch.setattr(clipboard_files, "files_on_clipboard",
                            lambda: pytest.fail("the clipboard must not be read"))
        monkeypatch.setattr(temp_sweep.time, "time", lambda: NOW)
        assert temp_sweep.sweep_at_startup(temp_dir=str(tmp_path)) == 0


class TestNonAsciiNames:
    NAME = "\u010cokolada \u0161\u0111\u017e \u010d\u0107.pdf"        # Čokolada šđž čć.pdf

    def test_a_clipboard_path_with_those_letters_protects_its_folder_whatever_the_case(self, tmp_path):
        folder = _make(tmp_path, COPY_PREFIX + "u", WEEK + 3600, directory=True)
        target = folder / self.NAME
        target.write_text("secret", encoding="utf-8")
        os.utime(folder, (NOW - WEEK - 3600, NOW - WEEK - 3600))      # the write touched it
        named = clipboard_files.names_inside(str(folder), {os.path.normcase(os.path.abspath(str(target).upper()))})
        assert named
        assert _sweep(tmp_path, {os.path.normcase(os.path.abspath(target))}) == 0
        assert folder.exists()

    def test_a_folder_holding_such_a_name_is_removed_whole_when_not_named(self, tmp_path):
        folder = _make(tmp_path, COPY_PREFIX + "v", WEEK + 3600, directory=True)
        (folder / self.NAME).write_text("secret", encoding="utf-8")
        os.utime(folder, (NOW - WEEK - 3600, NOW - WEEK - 3600))      # the write touched it
        assert _sweep(tmp_path, set()) == 1 and not folder.exists()


class TestTheClipboardIsOnlyRead:
    def test_reading_never_writes_or_clears(self, tmp_path):
        class _Strict(_FakeClipboard):
            def __getattr__(self, name):
                raise AssertionError(f"the clipboard must only be read, not {name}")
        clip = _Strict([str(tmp_path / "x.pdf")])
        assert clipboard_files.files_on_clipboard(_wx(clip)) is not None
        assert clip.closed == 1


class TestLeftoversOfEarlierVersions:
    """What an old install left in the temp folder, swept by the new version."""

    def test_old_leftovers_go_and_everything_else_stays(self, tmp_path):
        old_copy = _make(tmp_path, LEGACY_COPY_PREFIX + "k3j2h1", 400 * 24 * 3600, directory=True)
        young_copy = _make(tmp_path, LEGACY_COPY_PREFIX + "young", 3600, directory=True)
        on_clip = _make(tmp_path, LEGACY_COPY_PREFIX + "inuse", 400 * 24 * 3600, directory=True)
        # Earlier versions saved pastes and single copies as tmp<random>.png / .pdf:
        # they cannot be told from another program's files, so they must stay.
        unnamed_paste = _make(tmp_path, "tmpab12cd34.png", 400 * 24 * 3600)
        unnamed_copy = _make(tmp_path, "tmpzz99yy88.pdf", 400 * 24 * 3600)
        other_app = _make(tmp_path, "wz_copy", 400 * 24 * 3600, directory=True)
        other_app2 = _make(tmp_path, "other-wz_copy_x", 400 * 24 * 3600, directory=True)
        held = {os.path.normcase(os.path.abspath(on_clip / "report.pdf"))}
        assert _sweep(tmp_path, held) == 1
        assert not old_copy.exists()
        for kept in (young_copy, on_clip, unnamed_paste, unnamed_copy, other_app, other_app2):
            assert kept.exists()

    def test_a_second_run_finds_nothing_more(self, tmp_path):
        _make(tmp_path, LEGACY_COPY_PREFIX + "a", 400 * 24 * 3600, directory=True)
        assert _sweep(tmp_path, set()) == 1
        assert _sweep(tmp_path, set()) == 0

    def test_an_unreadable_clipboard_keeps_every_old_copy_folder(self, tmp_path):
        old = _make(tmp_path, LEGACY_COPY_PREFIX + "a", 400 * 24 * 3600, directory=True)
        assert _sweep(tmp_path, None) == 0 and old.exists()


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
class TestJunctionsAreNeverFollowed:
    @staticmethod
    def _junction(link, target):
        import subprocess
        out = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                             capture_output=True)
        if out.returncode:
            pytest.skip("junction could not be created")

    def test_a_junction_inside_a_stale_folder_is_unlinked_not_followed(self, tmp_path):
        target = tmp_path / "outside"
        target.mkdir()
        (target / "precious.txt").write_text("mine")
        temp = tmp_path / "temp"
        temp.mkdir()
        folder = _make(temp, COPY_PREFIX + "j", WEEK + 3600, directory=True)
        self._junction(folder / "link", target)
        os.utime(folder, (NOW - WEEK - 3600, NOW - WEEK - 3600))
        _sweep(temp, set())
        assert (target / "precious.txt").read_text() == "mine"

    def test_a_junction_named_like_a_copy_folder_never_touches_its_target(self, tmp_path):
        target = tmp_path / "outside"
        target.mkdir()
        (target / "precious.txt").write_text("mine")
        temp = tmp_path / "temp"
        temp.mkdir()
        self._junction(temp / (COPY_PREFIX + "j"), target)
        stamp = NOW - 2 * WEEK
        os.utime(temp / (COPY_PREFIX + "j"), (stamp, stamp))      # follows: ages the target too
        _sweep(temp, set())
        assert (target / "precious.txt").read_text() == "mine"
