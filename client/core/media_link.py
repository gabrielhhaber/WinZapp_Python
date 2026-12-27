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

A link is only trusted while the copy is where it was and still the file that
was saved: same size and, when its date changed, same content. Otherwise
is_usable_cache_file() (core/media_save.py) says no, and the message is fetched
again. The link itself stays, for a copy on a disk that is only unplugged; a
download that succeeds replaces it.

A file WhatsApp cannot send again is never linked (can_be_fetched_again()): the
encrypted copy would be the only one WinZapp is sure to keep.

**The target path is stored in plain text**, unlike the encrypted cache: the
cache checks have only a path, no account key. It names a file that sits
unencrypted on the user's disk anyway; the content is never copied into the
link, and the path never goes to the log.
"""

import hashlib
import os
from dataclasses import dataclass

from core import media_failure
from core.media_save import write_file_atomically

_MAGIC_FAMILY = b"WZLINK/"
#: First bytes of a link file. A Fernet token starts with "gAAAAA", so an
#: encrypted cache file can never be taken for one. Version 1 (never released)
#: had no date nor digest and reads as a broken link.
LINK_MAGIC = _MAGIC_FAMILY + b"2\n"

#: Larger than any link file can be (a Windows path is at most 32 767 UTF-16
#: units); anything bigger is an encrypted cache file and is never read whole
#: just to find out.
MAX_LINK_BYTES = 128 * 1024


class SavedCopyMissing(FileNotFoundError):
    """The Save As copy a link points to is gone or was replaced. Its text
    never holds the path: readers log it."""


@dataclass(frozen=True)
class SavedCopy:
    """What a link says about the copy."""
    target: str
    size: int
    mtime_ns: int
    digest: str


def is_link(data) -> bool:
    return isinstance(data, (bytes, bytearray)) and data.startswith(_MAGIC_FAMILY)


def link_payload(copy: SavedCopy) -> bytes:
    """The bytes of a link to *copy*."""
    return LINK_MAGIC + f"{copy.size}\n{copy.mtime_ns}\n{copy.digest}\n{copy.target}".encode("utf-8")


def parse_link(data: bytes):
    """The SavedCopy of a link, else None."""
    if not is_link(data) or not data.startswith(LINK_MAGIC):
        return None
    try:
        size, mtime_ns, digest, target = bytes(
            data[len(LINK_MAGIC):]).decode("utf-8").split("\n", 3)
        copy = SavedCopy(target, int(size), int(mtime_ns), digest)
    except (UnicodeDecodeError, ValueError):
        return None
    if copy.size < 0 or "\0" in target or not os.path.isabs(target):
        return None
    return copy


def _file_digest(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def link_is_intact(data: bytes) -> bool:
    """Whether the copy a link names is still there and still the same file."""
    copy = parse_link(data)
    if copy is None:
        return False
    try:
        now = os.stat(copy.target)
        return now.st_size == copy.size and (
            now.st_mtime_ns == copy.mtime_ns or _file_digest(copy.target) == copy.digest)
    except (OSError, ValueError):
        return False


def read_linked(data: bytes) -> bytes:
    """The content of the copy a link names. Raises SavedCopyMissing when the
    link is broken, so a reader fails the way a missing file fails."""
    copy = parse_link(data)
    if copy is None:
        raise SavedCopyMissing("not a saved-copy link")
    try:
        with open(copy.target, "rb") as fh:
            same_date = os.fstat(fh.fileno()).st_mtime_ns == copy.mtime_ns
            content = fh.read()
    except (OSError, ValueError) as exc:
        # `from None`: the original names the path, and tracebacks are logged.
        raise SavedCopyMissing(f"the saved copy cannot be read ({type(exc).__name__})") from None
    if len(content) != copy.size or not (
            same_date or hashlib.sha256(content).hexdigest() == copy.digest):
        raise SavedCopyMissing("the saved copy changed")
    return content


def linked_size(data) -> int:
    """How large the copy named by *data* is, 0 when *data* is no link. For the
    readers with a size limit: the link itself is always small."""
    copy = parse_link(data)
    return copy.size if copy else 0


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
    return data if is_link(data) else None


def can_be_fetched_again(msg) -> bool:
    """Whether WhatsApp may send *msg*'s file again. Not for a message still to
    be sent, an imported one, or one the engine said is gone."""
    from core.transcription.stored import is_unsent
    return not (is_unsent(msg) or msg.get("_send_failed") or msg.get("_imported_local")
                or media_failure.noted(msg))


def link_cache_to_saved_copy(cache_path: str, saved_path: str, content: bytes,
                             mtime_ns: int) -> bool:
    """Replace a message's cache file with a link to its Save As copy, which
    write_file_atomically() has just written with *content* at *mtime_ns*.

    Returns whether the link was written. A failure leaves the cache as it
    was, which is always safe: the save itself has already succeeded, and the
    old cache copy still reads. So does a file somebody else has written there
    in the meantime.
    """
    target = os.path.abspath(saved_path)
    copy = SavedCopy(target, len(content), mtime_ns, hashlib.sha256(content).hexdigest())
    try:
        now = os.stat(target)
        if not content or (now.st_size, now.st_mtime_ns) != (copy.size, mtime_ns):
            return False
        directory = os.path.dirname(cache_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        write_file_atomically(cache_path, link_payload(copy))
    except OSError:
        return False
    return True


def use_saved_copy_enabled(settings) -> bool:
    """Whether Settings > Armazenamento says to link Save As copies."""
    storage = (settings or {}).get("storage") if isinstance(settings, dict) else None
    return bool(isinstance(storage, dict) and storage.get("use_saved_copy_as_cache", False))
