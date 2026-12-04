"""What the whole process holds, for slowdowns that grow with the hours
(issue #992): memory, Windows handles and the Python object types that
multiply. Counts only, never a name, JID or text.

``snapshot`` and ``growth_line`` are pure; ``read_process_numbers`` needs
Windows and answers ``None`` fields elsewhere.
"""

import gc
import sys
from collections import Counter

TOP_TYPES = 6


def read_process_numbers():
    """(working set MB, private MB, Windows handle count), each None if unknown."""
    if sys.platform != "win32":
        return None, None, None
    try:
        import ctypes
        from ctypes import wintypes

        class _Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t),
                        ("PrivateUsage", ctypes.c_size_t)]

        kernel32 = ctypes.WinDLL("kernel32")
        psapi = ctypes.WinDLL("psapi")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Counters),
                                               wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        kernel32.GetProcessHandleCount.argtypes = [wintypes.HANDLE,
                                                   ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetProcessHandleCount.restype = wintypes.BOOL
        process = kernel32.GetCurrentProcess()
        counters = _Counters()
        counters.cb = ctypes.sizeof(_Counters)
        working = private = None
        if psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
            working = counters.WorkingSetSize // (1024 * 1024)
            private = counters.PrivateUsage // (1024 * 1024)
        handles = wintypes.DWORD()
        count = int(handles.value) if kernel32.GetProcessHandleCount(
            process, ctypes.byref(handles)) else None
        return working, private, count
    except Exception:
        return None, None, None


def snapshot():
    """Live Python objects: (total, Counter of type name -> count)."""
    objects = gc.get_objects()
    return len(objects), Counter(type(obj).__name__ for obj in objects)


def growth_line(working, private, handles, total, types, baseline):
    """The census line; *baseline* is the first snapshot (total, Counter) or None."""
    def shown(value):
        return "n/a" if value is None else str(value)
    line = (f"[process-census] rss_mb={shown(working)} private_mb={shown(private)} "
            f"os_handles={shown(handles)} py_objects={total}")
    if baseline is None:
        return line
    first_total, first_types = baseline
    grown = sorted(((count - first_types.get(name, 0), name)
                    for name, count in types.items()), reverse=True)
    grown = [f"{name}+{delta}" for delta, name in grown[:TOP_TYPES] if delta > 0]
    return (f"{line} since_first={total - first_total:+d}"
            + (f" top_growth={','.join(grown)}" if grown else ""))
