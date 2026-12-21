"""Writing a media file to disk without leaving a broken one behind.

Reported live: a 424 MB document saved with Ctrl+Shift+S to D:\\ never
arrived there. The download itself succeeded (292 s), but Save As first wrote
an encrypted copy into WinZapp's own media cache on C:, which had 245 MB free.
That write failed half way, the error was swallowed without a word, and the
cache was left holding a 0-byte ``.wzmedia`` — which every later attempt took
for "already downloaded", so retrying could never work either.

Three rules come out of that, and they live here so every writer shares them:

* a file is written to ``<name>.part`` and renamed into place only once it is
  complete, so a failed write never leaves a truncated file under the real
  name (and never destroys the file it was replacing);
* an empty cache file is not a cached file — an encrypted payload is never
  empty, so a 0-byte one can only be the remains of a failed write;
* "the disk is full" is recognised, so the user can be told that instead of
  a raw Python error or nothing at all.
"""

import errno
import os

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


def write_file_atomically(path: str, data: bytes) -> None:
    """Write *data* to *path*, or leave *path* exactly as it was.

    The partial file is removed on any failure and the exception re-raised,
    so the caller still decides what to tell the user.
    """
    part = f"{path}.part"
    try:
        with open(part, "wb") as fh:
            fh.write(data)
        os.replace(part, path)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise


def is_usable_cache_file(path: str) -> bool:
    """Whether *path* is a cached media file worth reading.

    Discarded on the way, so the message reads as not downloaded and is
    fetched again:

    * an empty file — what a failed write left behind before writes went
      through write_file_atomically(); kept, it would make every later
      download skip itself as "already on disk";
    * a link to a Save As copy (core/media_link.py) whose copy was deleted,
      moved or replaced.
    """
    from core.media_link import MAX_LINK_BYTES, link_is_intact, read_link_file

    try:
        size = os.path.getsize(path)
    except OSError:
        return False
    if size > 0:
        if size > MAX_LINK_BYTES:
            return True
        link = read_link_file(path)
        if link is None or link_is_intact(link):
            return True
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
