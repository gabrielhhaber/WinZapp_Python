"""Remove one file only if it is still the file that was reviewed.

A path can be pointed at another file between the last look and the delete.
On Windows the file is therefore opened first, with delete access and without
sharing delete, which both proves identity from the open handle (file index,
size, time, not a link) and keeps anyone else from renaming or replacing it
until it is marked for deletion. A file another program holds open cannot be
opened that way and is left alone. Elsewhere only a last look and the plain
delete are possible, and the remaining gap is documented
(docs/reference/storage-management.md).
"""
from __future__ import annotations

import os

from .types import unsafe

_DELETE = 0x00010000
_READ_ATTRIBUTES = 0x80
_SHARE_READ_WRITE = 0x3
_OPEN_EXISTING = 3
_OPEN_REPARSE_POINT = 0x00200000
_BACKUP_SEMANTICS = 0x02000000
_FILE_DISPOSITION_INFO = 4
_FILE_ID_INFO = 18
_ATTRIBUTE_DIRECTORY = 0x10
_ATTRIBUTE_REPARSE_POINT = 0x400
_EPOCH_100NS = 116444736000000000


_api = None


def _windows_api():
    """The structure and the typed kernel calls, built once."""
    global _api
    if _api is None:
        import ctypes
        from ctypes import wintypes

        class Information(ctypes.Structure):
            _fields_ = [("attributes", wintypes.DWORD), ("created", wintypes.FILETIME),
                        ("accessed", wintypes.FILETIME), ("written", wintypes.FILETIME),
                        ("volume", wintypes.DWORD), ("size_high", wintypes.DWORD),
                        ("size_low", wintypes.DWORD), ("links", wintypes.DWORD),
                        ("index_high", wintypes.DWORD), ("index_low", wintypes.DWORD)]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                       wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                       wintypes.HANDLE)
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.GetFileInformationByHandle.argtypes = (wintypes.HANDLE, ctypes.POINTER(Information))
        kernel.SetFileInformationByHandle.argtypes = (wintypes.HANDLE, ctypes.c_int,
                                                      wintypes.LPVOID, wintypes.DWORD)
        kernel.GetFileInformationByHandleEx.argtypes = (wintypes.HANDLE, ctypes.c_int,
                                                        wintypes.LPVOID, wintypes.DWORD)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        _api = (Information, kernel)
    return _api


def same_file_id(inode: int, full_id, index64: int) -> bool:
    """Whether the id the handle reports is the reviewed file's ``st_ino``.

    Python's ``st_ino`` on Windows is the complete FILE_ID_INFO id (128 bits on
    ReFS, a 64-bit index with its sequence number on NTFS). *full_id* is that id
    read from the handle, compared whole. Where the system cannot give it
    (*full_id* None) the older 64-bit index is compared exactly, and only for an
    inode that fits in 64 bits: nothing is cut off to make two ids look alike.
    """
    if full_id is not None:
        return inode == full_id
    return 0 <= inode < (1 << 64) and inode == index64


def _full_file_id(kernel, handle):
    """The handle's complete file id (FILE_ID_INFO), or None when unavailable."""
    import ctypes

    class FileIdInfo(ctypes.Structure):
        _fields_ = [("volume", ctypes.c_ulonglong), ("identifier", ctypes.c_ubyte * 16)]

    info = FileIdInfo()
    if not kernel.GetFileInformationByHandleEx(handle, _FILE_ID_INFO, ctypes.byref(info),
                                               ctypes.sizeof(info)):
        return None
    return int.from_bytes(bytes(info.identifier), "little")


def _remove_windows(path, inode, size, mtime_ns):
    import ctypes

    Information, kernel = _windows_api()
    handle = kernel.CreateFileW(path, _DELETE | _READ_ATTRIBUTES, _SHARE_READ_WRITE, None,
                                _OPEN_EXISTING, _OPEN_REPARSE_POINT | _BACKUP_SEMANTICS, None)
    if handle == ctypes.c_void_p(-1).value:
        return False                      # in use, vanished or refused: not ours to remove
    try:
        info = Information()
        if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
            return False
        if info.attributes & (_ATTRIBUTE_REPARSE_POINT | _ATTRIBUTE_DIRECTORY):
            return False
        written = (info.written.dwHighDateTime << 32) | info.written.dwLowDateTime
        if (not same_file_id(inode, _full_file_id(kernel, handle),
                             (info.index_high << 32) | info.index_low)
                or (info.size_high << 32) | info.size_low != size
                or (written - _EPOCH_100NS) * 100 != mtime_ns):
            return False
        flag = ctypes.c_ubyte(1)               # FILE_DISPOSITION_INFO is one BOOLEAN
        # True also when someone else holds it open with delete sharing: it is then
        # only delete-pending and the caller's rmdir of its folder tells the truth.
        return bool(kernel.SetFileInformationByHandle(
            handle, _FILE_DISPOSITION_INFO, ctypes.byref(flag), ctypes.sizeof(flag)))
    finally:
        kernel.CloseHandle(handle)        # the file goes when the handle closes


def remove_file(path, inode, size, mtime_ns) -> bool:
    """True when the file, verified as the reviewed one, was removed."""
    if os.name == "nt":
        try:
            return _remove_windows(path, inode, size, mtime_ns)
        except (OSError, AttributeError, ValueError):
            return False
    try:
        info = os.lstat(path)
        if (unsafe(info) or info.st_ino != inode or info.st_size != size
                or info.st_mtime_ns != mtime_ns):
            return False
        os.remove(path)
    except OSError:
        return False
    return True
