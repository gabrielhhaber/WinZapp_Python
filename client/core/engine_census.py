"""Memory and CPU of the WhatsApp engine's processes, and the system's RAM.

The WPPConnect engine is a Node process (started with a heap of up to 4 GB)
and the Chrome it drives, at normal priority. On a computer with 4 GB of
RAM or two cores they can push Windows into paging, or take the CPU from
the UI thread and the screen reader. Lowering their priority would also slow
calls, whose audio and video run in that Chrome, so the first step is to
measure. Every census interval this writes one line: how many engine
processes run, their working set and private memory, the CPU they used since
the last line (in cores), and the RAM Windows has left.

"Engine processes" are every process WinZapp started, directly or not
(node.exe and its Chrome, the Neonize bridge, ffmpeg), plus any whose
executable lives in WinZapp's folder (a Node shared with another account's
WinZapp), other than WinZapp itself. Counts only: no path, command
line or window title. ``engine_line`` is pure; ``measure`` answers ``None``
off Windows or on any error.
"""

import os
import sys
import time

_previous = {}


def engine_line(numbers, ram):
    """The census line for a ``measure()`` result and ``(free MB, load %)``."""
    free_mb, load = ram if ram else (None, None)
    system = (f"system ram_free={'?' if free_mb is None else f'{free_mb}MB'} "
              f"ram_load={'?' if load is None else f'{load}%'}")
    if numbers is None:
        return f"[ui-census] engine processes: unknown; {system}"
    count, working_mb, private_mb, cores = numbers
    cpu = "?" if cores is None else f"{cores:.2f} cores"
    return (f"[ui-census] engine processes: n={count} working_set={working_mb}MB "
            f"private={private_mb}MB cpu={cpu} since the last line; {system}")


def engine_pids(rows, image_of, root_dir, own_pids):
    """The engine processes among ``(pid, parent pid)`` *rows*: an image
    under *root_dir*, or a descendant of one or of *own_pids*, never one of
    *own_pids* itself. A descendant counts because the engine need not live
    in WinZapp's folder: run from source, the Neonize bridge is a Python of
    its own folder's virtual environment, started by WinZapp.

    ``image_of(pid)`` returns the executable path or None. Pure, for tests.
    """
    root = os.path.normcase(os.path.abspath(root_dir)).rstrip("\\/") + os.sep
    parents = dict(rows)
    inside = set()
    for pid, _parent in rows:
        if pid in own_pids:
            continue
        image = image_of(pid)
        if image and os.path.normcase(image).startswith(root):
            inside.add(pid)
    roots = inside | set(own_pids)
    engine = set(inside)
    for pid, _parent in rows:
        if pid in own_pids or pid in engine:
            continue
        seen = set()
        parent = parents.get(pid)
        while parent and parent not in seen:
            if parent in roots:
                engine.add(pid)
                break
            seen.add(parent)
            parent = parents.get(parent)
    return engine


def cores_since_last(cpu_seconds, now, previous):
    """CPU cores used on average since *previous* ``(cpu_seconds, now)``;
    None on the first call or when processes left (the total went down)."""
    if not previous:
        return None
    last_cpu, last_now = previous
    if now <= last_now or cpu_seconds < last_cpu:
        return None
    return (cpu_seconds - last_cpu) / (now - last_now)


# ── Windows probes ──────────────────────────────────────────────────────────

def _process_rows(kernel32, ctypes, wintypes):
    class _Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)
    if snapshot in (None, wintypes.HANDLE(-1).value):
        return []
    rows = []
    try:
        entry = _Entry()
        entry.dwSize = ctypes.sizeof(entry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            rows.append((entry.th32ProcessID, entry.th32ParentProcessID))
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return rows


def measure(root_dir, own_pids=None, clock=time.monotonic):
    """``(count, working set MB, private MB, cores since last call)`` for the
    engine processes, or None."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        from core import process_census

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi")
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4
        counters_type = process_census._process_counters()
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(counters_type),
                                               wintypes.DWORD]

        handles = {}

        def _open(pid):
            if pid not in handles:
                handles[pid] = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED
            return handles[pid]

        # Another account's WinZapp lives in the same folder: not the engine.
        own_image = os.path.basename(sys.executable).lower()

        def image_of(pid):
            image = _image(pid)
            if image and os.path.basename(image).lower() == own_image:
                return None
            return image

        def _image(pid):
            handle = _open(pid)
            if not handle:
                return None
            size = wintypes.DWORD(1024)
            buffer = ctypes.create_unicode_buffer(size.value)
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return None
            return buffer.value

        try:
            rows = _process_rows(kernel32, ctypes, wintypes)
            own = set(own_pids or ()) | {os.getpid()}
            pids = engine_pids(rows, image_of, root_dir, own)
            working = private = 0
            cpu_seconds = 0.0
            for pid in pids:
                handle = _open(pid)
                if not handle:
                    continue
                counters = counters_type()
                counters.cb = ctypes.sizeof(counters)
                if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                    working += counters.WorkingSetSize
                    private += counters.PrivateUsage
                created, exited, kernel, user = (ctypes.c_ulonglong() for _ in range(4))
                if kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                            ctypes.byref(kernel), ctypes.byref(user)):
                    cpu_seconds += (kernel.value + user.value) / 1e7
        finally:
            for handle in handles.values():
                if handle:
                    kernel32.CloseHandle(handle)
        now = clock()
        key = os.path.normcase(root_dir)
        cores = cores_since_last(cpu_seconds, now, _previous.get(key))
        _previous[key] = (cpu_seconds, now)
        mb = 1024 * 1024
        return len(pids), int(working // mb), int(private // mb), cores
    except Exception:
        return None


def system_ram():
    """``(free MB, load %)`` or None."""
    if sys.platform != "win32":
        return None
    try:
        from core import environment_report

        _total, free, load = environment_report._memory()
        return free, load
    except Exception:
        return None
