"""A media cache entry that points to the user's own Save As copy.

Settings > Armazenamento > "use the saved copy" (``storage.use_saved_copy_as_cache``):
after a Save As, the message's cache file (``media/<id>.wzmedia`` or
``voice_messages/<id>.msv``) stops holding a second, encrypted copy of the
file and holds a few bytes naming the copy instead. Asked for after a 424 MB
document saved to D:\\ could not be written because the cache on C: was full:
someone who keeps their files on another disk should not need them twice.

Every reader of the cache decrypts through ``core.utils.decrypt_bytes()``,
which hands a link to read_linked() instead of Fernet — so Open, play, copy
and Save As read the saved copy without each of them knowing about links.

A link is only trusted while the copy is where it was and the same size. A
copy deleted, moved or overwritten by another file makes the link broken, and
is_usable_cache_file() (core/media_save.py) removes it: the message then reads
as not downloaded and is fetched again, exactly as before the setting.

**The target path is stored in plain text**, unlike the encrypted cache, so a
link can be checked without the account key — the cache checks that need it
(row focus, the Media tab's scan, the play path) have only a path. It names a
file that sits unencrypted on the user's disk anyway; the content is never
copied into the link.
"""

import os

from core.media_save import write_file_atomically

#: First bytes of a link file. A Fernet token starts with "gAAAAA", so an
#: encrypted cache file can never be taken for one.
LINK_MAGIC = b"WZLINK/1\n"

#: Larger than any link file can be (a Windows path is at most 32 767 UTF-16
#: units); anything bigger is an encrypted cache file and is never read whole
#: just to find out.
MAX_LINK_BYTES = 128 * 1024


class SavedCopyMissing(FileNotFoundError):
    """The Save As copy a link points to is gone or was replaced."""


def link_payload(target: str, size: int) -> bytes:
    """The bytes of a link to *target*, which is *size* bytes long."""
    return LINK_MAGIC + f"{int(size)}\n{target}".encode("utf-8")


def parse_link(data: bytes):
    """(target, size) when *data* is a link, else None."""
    if not isinstance(data, (bytes, bytearray)) or not data.startswith(LINK_MAGIC):
        return None
    try:
        size_text, target = bytes(data[len(LINK_MAGIC):]).decode("utf-8").split("\n", 1)
        size = int(size_text)
    except (UnicodeDecodeError, ValueError):
        return None
    if not target or size < 0:
        return None
    return target, size


def link_is_intact(data: bytes) -> bool:
    """Whether the copy a link names is still there, with the same size."""
    parsed = parse_link(data)
    if parsed is None:
        return False
    target, size = parsed
    try:
        return os.path.getsize(target) == size
    except OSError:
        return False


def read_linked(data: bytes) -> bytes:
    """The content of the copy a link names. Raises SavedCopyMissing when the
    link is broken, so a reader fails the way a missing file fails."""
    parsed = parse_link(data)
    if parsed is None:
        raise SavedCopyMissing("not a saved-copy link")
    target, size = parsed
    try:
        with open(target, "rb") as fh:
            content = fh.read()
    except OSError as exc:
        raise SavedCopyMissing(str(exc)) from exc
    if len(content) != size:
        raise SavedCopyMissing("the saved copy changed")
    return content


def read_link_file(path: str):
    """The bytes of *path* when it is a link file, else None (also for an
    encrypted cache file, which is never read for this)."""
    try:
        if os.path.getsize(path) > MAX_LINK_BYTES:
            return None
        with open(path, "rb") as fh:
            data = fh.read(MAX_LINK_BYTES + 1)
    except OSError:
        return None
    return data if data.startswith(LINK_MAGIC) else None


def link_cache_to_saved_copy(cache_path: str, saved_path: str) -> bool:
    """Replace a message's cache file with a link to its Save As copy.

    Returns whether the link was written. A failure leaves the cache as it
    was (write_file_atomically), which is always safe: the save itself has
    already succeeded, and the old cache copy still reads.
    """
    target = os.path.abspath(saved_path)
    try:
        size = os.path.getsize(target)
    except OSError:
        return False
    if size <= 0:
        return False
    directory = os.path.dirname(cache_path)
    try:
        if directory:
            os.makedirs(directory, exist_ok=True)
        write_file_atomically(cache_path, link_payload(target, size))
    except OSError:
        return False
    return True


def use_saved_copy_enabled(settings) -> bool:
    """Whether Settings > Armazenamento says to link Save As copies."""
    storage = (settings or {}).get("storage") if isinstance(settings, dict) else None
    return bool(isinstance(storage, dict) and storage.get("use_saved_copy_as_cache", False))
