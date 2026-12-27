"""Whether a folder lives where a file can be told apart from its replacement.

The storage manager removes a file only when it is still the file it measured:
same file id, size and time (core/storage_manager/safe_remove.py). That is only
a proof where the file system keeps a real, lasting id for each file.

* NTFS and ReFS do: the id is the file's own record (64 bits with a sequence
  number on NTFS, 128 bits on ReFS) and is not given to another file while the
  file exists.
* FAT, FAT32 and exFAT have no such id. Windows derives one from the file's
  directory entry (documented only as not guaranteed stable), which a rename
  or a new file can reuse.
* A network share gives the id its server makes up, and the client cannot say
  how; a removable or unrecognised file system tells nothing.

Where the id is not a proof, nothing is removed: the measurement says why and
lists no item. Elsewhere than Windows the inode of the usual local file systems
is a proof, but this was not tested on macOS or Linux, which are left as they
were (reliable). A guess by name, size or time is never a fallback.
"""
from __future__ import annotations

import os

RELIABLE = "reliable"
UNRELIABLE = "unreliable"

_RELIABLE_SYSTEMS = frozenset({"NTFS", "REFS"})
_DRIVE_REMOTE = 4


def _windows_volume(path):
    """(file system name, drive type) of the volume holding *path*, or (None, None)."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetVolumePathNameW.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    kernel.GetDriveTypeW.argtypes = (wintypes.LPCWSTR,)
    kernel.GetVolumeInformationW.argtypes = (
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID,
        wintypes.LPVOID, wintypes.LPWSTR, wintypes.DWORD)
    root = ctypes.create_unicode_buffer(1024)
    if not kernel.GetVolumePathNameW(os.path.realpath(path), root, len(root)):
        return None, None
    name = ctypes.create_unicode_buffer(64)
    if not kernel.GetVolumeInformationW(root.value, None, 0, None, None, None, name, len(name)):
        return None, kernel.GetDriveTypeW(root.value)
    return name.value, kernel.GetDriveTypeW(root.value)


def identity_support(path, query=None, system=None) -> str:
    """RELIABLE when the file ids under *path* prove what a file is, otherwise
    UNRELIABLE. *query* and *system* stand in for the Windows call and the
    operating system in tests."""
    if (system or os.name) != "nt":
        return RELIABLE
    try:
        path = os.path.realpath(path)            # a junction or link to another drive
        fs_name, drive_type = (query or _windows_volume)(path)
    except (OSError, AttributeError, ValueError):
        return UNRELIABLE
    if str(path).startswith(("\\\\", "//")) and not str(path).startswith(("\\\\?\\", "//?/")):
        return UNRELIABLE                        # a UNC path is a share
    if drive_type == _DRIVE_REMOTE or not fs_name:
        return UNRELIABLE
    return RELIABLE if fs_name.upper() in _RELIABLE_SYSTEMS else UNRELIABLE
