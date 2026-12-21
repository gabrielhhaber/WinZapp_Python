"""Temp folders that hold decrypted phone backups, and the sweep of leftovers.

Reading an encrypted iPhone backup or an Android ``.crypt15`` writes the
decrypted WhatsApp database to a folder in ``%TEMP%``. WinZapp deletes it when
the import is done and when it closes, but a hard kill (Task Manager, a crash,
a power cut) leaves the folder behind with the whole history readable.

Each folder's name carries the id of the WinZapp process that made it, so the
next start can delete the folders whose process is gone without touching
those of another WinZapp still running (one per account).
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import tempfile
import threading
import time
from typing import Callable

IOS_CACHE_PREFIX = "winzapp-ios-cache-"
IOS_EXTRACT_PREFIX = "winzapp-ios-bkp-"
ANDROID_DB_PREFIX = "winzapp-android-db-"
_PREFIXES = (IOS_CACHE_PREFIX, IOS_EXTRACT_PREFIX, ANDROID_DB_PREFIX)

# Folders made before the names carried a process id: no owner to ask, so
# they go once they are clearly no longer in use.
_UNOWNED_MAX_AGE_SECONDS = 24 * 3600


def decrypted_temp_dir(prefix: str) -> tempfile.TemporaryDirectory:
    """A temp folder for a decrypted backup, named after this process."""
    return tempfile.TemporaryDirectory(
        prefix=f"{prefix}{os.getpid()}-", ignore_cleanup_errors=True
    )


def _owner_pid(name: str) -> int | None:
    """The process id in a decrypted-backup folder's name; None if it has none,
    and -1 when the name is not one of ours."""
    for prefix in _PREFIXES:
        if name.startswith(prefix):
            head, sep, _rest = name[len(prefix):].partition("-")
            return int(head) if sep and head.isdigit() else None
    return -1


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            return True
        return True
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        # Access denied still means it exists; anything else means it is gone.
        return ctypes.get_last_error() == 5
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def sweep_leftover_decrypted_dirs(
    temp_root: str | None = None,
    *,
    is_alive: Callable[[int], bool] = _pid_alive,
    now: float | None = None,
) -> int:
    """Delete decrypted-backup folders whose WinZapp process is gone.

    Returns how many were deleted. Never raises.
    """
    root = temp_root or tempfile.gettempdir()
    now = time.time() if now is None else now
    removed = 0
    try:
        entries = list(os.scandir(root))
    except OSError:
        return 0
    for entry in entries:
        pid = _owner_pid(entry.name)
        if pid == -1:
            continue
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
            if pid is None:
                if now - entry.stat(follow_symlinks=False).st_mtime < _UNOWNED_MAX_AGE_SECONDS:
                    continue
            elif is_alive(pid):
                continue
            shutil.rmtree(entry.path, ignore_errors=True)
            if not os.path.exists(entry.path):
                removed += 1
        except OSError:
            continue
    if removed:
        logging.info("[local-import] deleted %d decrypted backup folder(s) left by a closed WinZapp", removed)
    return removed


def sweep_leftover_decrypted_dirs_in_background() -> None:
    """Run the sweep on a worker: listing %TEMP% can take a while."""
    threading.Thread(
        target=sweep_leftover_decrypted_dirs,
        daemon=True,
        name="local_history_import-sweep_temp",
    ).start()
