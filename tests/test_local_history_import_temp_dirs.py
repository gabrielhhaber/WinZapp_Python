"""Decrypted phone backups left in %TEMP% by a WinZapp that was killed.

Each folder's name carries the id of the process that made it. The next
start deletes the folders whose process is gone, and leaves those of a
WinZapp still running (another account) alone.
"""

import os
import time

from core.local_history_import import temp_dirs
from core.local_history_import.temp_dirs import (
    ANDROID_DB_PREFIX,
    IOS_CACHE_PREFIX,
    IOS_EXTRACT_PREFIX,
    decrypted_temp_dir,
    sweep_leftover_decrypted_dirs,
)


def _folder(root, name, *, age_seconds=0):
    path = root / name
    path.mkdir()
    (path / "ChatStorage.sqlite").write_bytes(b"decrypted")
    if age_seconds:
        old = time.time() - age_seconds
        os.utime(path, (old, old))
    return path


def test_folders_are_named_after_this_process(monkeypatch, tmp_path):
    monkeypatch.setattr(temp_dirs.tempfile, "tempdir", str(tmp_path))
    td = decrypted_temp_dir(ANDROID_DB_PREFIX)
    try:
        name = os.path.basename(td.name)
        assert name.startswith(f"{ANDROID_DB_PREFIX}{os.getpid()}-")
    finally:
        td.cleanup()


def test_a_dead_process_folders_go_and_a_live_one_stays(tmp_path):
    dead = [
        _folder(tmp_path, f"{IOS_CACHE_PREFIX}111-abc"),
        _folder(tmp_path, f"{IOS_EXTRACT_PREFIX}111-def"),
        _folder(tmp_path, f"{ANDROID_DB_PREFIX}111-ghi"),
    ]
    live = _folder(tmp_path, f"{IOS_CACHE_PREFIX}222-abc")
    other = _folder(tmp_path, "someone-elses-folder")

    removed = sweep_leftover_decrypted_dirs(str(tmp_path), is_alive=lambda pid: pid == 222)

    assert removed == 3
    assert not any(p.exists() for p in dead)
    assert live.exists() and other.exists()


def test_folders_without_a_process_id_go_only_once_old(tmp_path):
    # Made before folders carried a process id: no owner to ask.
    fresh = _folder(tmp_path, f"{IOS_CACHE_PREFIX}abc123")
    stale = _folder(tmp_path, f"{ANDROID_DB_PREFIX}xyz789", age_seconds=2 * 24 * 3600)

    sweep_leftover_decrypted_dirs(str(tmp_path), is_alive=lambda _pid: False)

    assert fresh.exists()
    assert not stale.exists()


def test_this_process_counts_as_alive():
    assert temp_dirs._pid_alive(os.getpid()) is True
    assert temp_dirs._pid_alive(0) is False


def test_a_missing_temp_folder_is_not_an_error(tmp_path):
    assert sweep_leftover_decrypted_dirs(str(tmp_path / "missing")) == 0
