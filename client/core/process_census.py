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
HANDLE_TYPES_SHOWN = 10


_counters_class = None


def _process_counters():
    """The PROCESS_MEMORY_COUNTERS_EX structure, defined once: a class
    defined inside the census call is a new set of ctypes descriptors every
    ten minutes, which showed up as steadily growing CField objects."""
    global _counters_class
    if _counters_class is None:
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
        _counters_class = _Counters
    return _counters_class


def read_process_numbers():
    """(working set MB, private MB, Windows handle count), each None if unknown."""
    if sys.platform != "win32":
        return None, None, None
    try:
        import ctypes
        from ctypes import wintypes

        counters_type = _process_counters()
        kernel32 = ctypes.WinDLL("kernel32")
        psapi = ctypes.WinDLL("psapi")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(counters_type),
                                               wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        kernel32.GetProcessHandleCount.argtypes = [wintypes.HANDLE,
                                                   ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetProcessHandleCount.restype = wintypes.BOOL
        process = kernel32.GetCurrentProcess()
        counters = counters_type()
        counters.cb = ctypes.sizeof(counters_type)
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


def handle_types():
    """{type name: count} of this process's Windows handles, or None.

    Walks the system handle table (NtQuerySystemInformation, class 64), keeps
    the rows of this process and asks the kernel for each handle's type.
    Several megabytes and tens of milliseconds, so the census calls it off the
    UI thread. A diagnostic: any failure answers None.
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        ntdll = ctypes.WinDLL("ntdll")
        kernel32 = ctypes.WinDLL("kernel32")
        ntdll.NtQuerySystemInformation.argtypes = [
            ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
        ntdll.NtQuerySystemInformation.restype = ctypes.c_long
        ntdll.NtQueryObject.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong)]
        ntdll.NtQueryObject.restype = ctypes.c_long
        kernel32.GetCurrentProcessId.restype = wintypes.DWORD
        pid = int(kernel32.GetCurrentProcessId())

        class _Entry(ctypes.Structure):
            _fields_ = [("Object", ctypes.c_void_p), ("UniqueProcessId", ctypes.c_size_t),
                        ("HandleValue", ctypes.c_size_t), ("GrantedAccess", ctypes.c_ulong),
                        ("CreatorBackTraceIndex", ctypes.c_ushort),
                        ("ObjectTypeIndex", ctypes.c_ushort),
                        ("HandleAttributes", ctypes.c_ulong), ("Reserved", ctypes.c_ulong)]

        size = 8 * 1024 * 1024
        for _ in range(6):
            buffer = ctypes.create_string_buffer(size)
            needed = ctypes.c_ulong(0)
            status = ntdll.NtQuerySystemInformation(64, buffer, size, ctypes.byref(needed))
            if status == 0:
                break
            if status & 0xFFFFFFFF != 0xC0000004:
                return None
            size = max(size * 2, int(needed.value) + (1 << 20))
        else:
            return None
        header = ctypes.sizeof(ctypes.c_size_t) * 2
        total = ctypes.c_size_t.from_buffer(buffer).value
        rows = (_Entry * total).from_buffer(buffer, header)
        type_names = {}
        counts = Counter()
        info = ctypes.create_string_buffer(1024)
        for row in rows:
            if row.UniqueProcessId != pid:
                continue
            index = int(row.ObjectTypeIndex)
            name = type_names.get(index)
            if name is None:
                got = ctypes.c_ulong(0)
                if ntdll.NtQueryObject(row.HandleValue, 2, info, 1024, ctypes.byref(got)) == 0:
                    length = ctypes.c_ushort.from_buffer(info).value
                    pointer = ctypes.c_void_p.from_buffer(info, 8).value
                    name = ctypes.wstring_at(pointer, length // 2) if pointer else f"type{index}"
                else:
                    name = f"type{index}"
                type_names[index] = name
            counts[name] += 1
        return dict(counts)
    except Exception:
        return None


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


def handle_types_line(counts):
    """The handle census line: types by count, biggest first."""
    if not counts:
        return "[process-census] handle types: n/a"
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ("[process-census] handle types: "
            + ", ".join(f"{name}={count}" for name, count in ranked[:HANDLE_TYPES_SHOWN]))
