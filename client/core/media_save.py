"""Writing a media file to disk without leaving a broken one behind.

Reported live: a 424 MB document saved with Ctrl+Shift+S to D:\\ never
arrived there. The download itself succeeded (292 s), but Save As first wrote
an encrypted copy into WinZapp's own media cache on C:, which had 245 MB free.
That write failed half way, the error was swallowed without a word, and the
cache was left holding a 0-byte ``.wzmedia`` — which every later attempt took
for "already downloaded", so retrying could never work either.

Three rules come out of that, and they live here so every writer shares them:

* a file is written under a temporary name of its own and renamed into place
  only once it is complete, so a failed write never leaves a truncated file
  under the real name (and never destroys the file it was replacing);
* an empty cache file is not a cached file — an encrypted payload is never
  empty, so a 0-byte one can only be the remains of a failed write;
* "the disk is full" is recognised, so the user can be told that instead of
  a raw Python error or nothing at all.
"""

import errno
import logging
import os
import re
import secrets
import threading
import time

#: ERROR_HANDLE_DISK_FULL and ERROR_DISK_FULL. Python maps both to ENOSPC on
#: Windows, but an OSError built by hand (or by a library) may carry only the
#: winerror.
_DISK_FULL_WINERRORS = frozenset({39, 112})


def is_disk_full(exc: BaseException) -> bool:
    """Whether *exc* says the disk ran out of space."""
    if not isinstance(exc, OSError):
        return False
    if getattr(exc, "winerror", None) in _DISK_FULL_WINERRORS:
        return True
    return exc.errno == errno.ENOSPC


#: A partial file. Not ``<name>.part``: that may be a file of the user's (a
#: browser's unfinished download), and two writers of one path would share it.
#: Twelve characters, the room Windows keeps for a name in any folder, so it
#: fits wherever the real name does.
_PARTIAL_NAME = re.compile(r"wz[0-9a-f]{6}\.tmp")

#: Tries for a rename Windows refuses while somebody has the old file open (a
#: reader of the cache, another writer of the same path), and the wait between.
_REPLACE_TRIES = 6
_REPLACE_WAIT_SECONDS = 0.05


def _create_partial(directory: str):
    """(path, open binary file) of a new file nobody else has."""
    while True:
        path = os.path.join(directory, f"wz{secrets.token_hex(3)}.tmp")
        try:
            return path, open(path, "xb")
        except FileExistsError:
            continue


def _replace(part: str, path: str) -> None:
    for left in reversed(range(_REPLACE_TRIES)):
        try:
            os.replace(part, path)
            return
        except PermissionError:
            if not left:
                raise
            time.sleep(_REPLACE_WAIT_SECONDS)


def write_file_atomically(path: str, data: bytes, durable: bool = False) -> int:
    """Write *data* to *path*, or leave *path* exactly as it was. For a worker
    thread. Returns the file's modification time (ns), which tells this copy
    from one written there later.

    *durable* waits until the disk has the bytes, for a caller about to give up
    the only other copy. The partial file is removed on any failure and the
    exception re-raised, so the caller still decides what to tell the user.
    """
    part, handle = _create_partial(os.path.dirname(path))
    try:
        with handle:
            handle.write(data)
            if durable:
                handle.flush()
                os.fsync(handle.fileno())
        written_at = os.stat(part).st_mtime_ns
        _replace(part, path)
        return written_at
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise


def sweep_partial_files(folders, now=None, max_age_seconds=3600) -> int:
    """Remove from the cache *folders* what a process killed while writing left
    there. A recent one may be another thread's, being written now."""
    now = time.time() if now is None else now
    removed = 0
    for folder in folders:
        try:
            names = [n for n in os.listdir(folder) if _PARTIAL_NAME.fullmatch(n)]
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            try:
                if now - os.stat(path).st_mtime >= max_age_seconds:
                    os.remove(path)
                    removed += 1
            except OSError:
                continue
    if removed:
        logging.info("[media] removed %d unfinished cache file(s)", removed)
    return removed


def start_partial_sweep(folders) -> None:
    """sweep_partial_files() off the start-up path."""
    threading.Thread(target=sweep_partial_files, args=(tuple(folders),),
                     daemon=True, name="media_save-sweep_partial").start()


def has_cache_entry(path: str) -> bool:
    """Whether something is stored under *path*: a file, or a link to a Save As
    copy. Asks only the local cache, so the window's thread may call it;
    whether the entry can be read is is_usable_cache_file()'s answer."""
    try:
        return os.path.getsize(path) > 0
    except OSError:
        return False


def is_usable_cache_file(path: str) -> bool:
    """Whether *path* is a cached media file worth reading. **For a worker
    thread**: a link's copy may be on a network disk that is off, and asking
    for it then takes some twenty seconds.

    Not usable, so the message reads as not downloaded and is fetched again:

    * an empty file, which is removed: what a failed write left behind before
      writes went through write_file_atomically();
    * a link to a Save As copy (core/media_link.py) whose copy is not there or
      was replaced. The link stays: the copy may be on a disk that is only
      unplugged. A download that succeeds writes over it.
    """
    from core.media_link import MAX_LINK_BYTES, link_is_intact, read_link_file

    try:
        size = os.path.getsize(path)
    except OSError:
        return False
    if size > MAX_LINK_BYTES:
        return True
    if size > 0:
        link = read_link_file(path)
        return link is None or link_is_intact(link)
    try:
        os.remove(path)
    except OSError:
        pass
    return False


def drive_label(path: str) -> str:
    """The drive (``D:\\``) holding *path*, or its folder when there is none.

    What the user is told is full: the place they picked, in the form a
    screen reader says clearly.
    """
    full = os.path.abspath(path)
    drive = os.path.splitdrive(full)[0]
    if drive:
        return drive + os.sep
    return os.path.dirname(full)
