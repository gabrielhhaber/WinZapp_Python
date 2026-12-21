"""One log line describing the machine, written once per launch.

The UI freezes are reported on some computers and not on others, and every
log so far has had to be paired with questions to the user (how much RAM,
what disk, which screen reader). This line answers them from the log itself:
processor count, RAM, power source, the kind of disk the account's data
lives on, the screen readers running and their versions, the engine.

Collected on a worker thread: reading a file version or asking a disk for
its properties can stall for a moment, and the UI must not wait for it.
Never a path, a user name, a JID or a serial number: the data folder sits
under the Windows user name, so only its disk's kind and free space are
written. ``environment_line`` is pure; the probes answer ``None`` off
Windows or on any error.
"""

import logging
import os
import platform
import shutil
import sys
import threading

#: Screen reader processes worth naming, by executable (lower case). Any
#: other reader still shows through Windows' own "screen reader" flag.
SCREEN_READER_PROCESSES = {
    "nvda.exe": "NVDA",
    "jfw.exe": "JAWS",
    "narrator.exe": "Narrator",
}

_BUS_TYPES = {1: "scsi", 3: "ata", 7: "usb", 8: "raid", 10: "sas", 11: "sata",
              12: "sd", 13: "mmc", 14: "virtual", 15: "file-backed", 17: "nvme"}
_DRIVE_TYPES = {2: "removable", 3: "fixed", 4: "network", 5: "cdrom", 6: "ramdisk"}


def _value(value, suffix=""):
    return "?" if value is None else f"{value}{suffix}"


def environment_line(info):
    """The ``[environment]`` line for a ``collect()`` result."""
    readers = ", ".join(info.get("screen_readers") or ()) or "none running"
    flag = info.get("screen_reader_flag")
    return (
        "[environment] "
        f"app={_value(info.get('app_version'))} "
        f"engine={_value(info.get('engine'))} "
        f"frozen={'yes' if info.get('frozen') else 'no'} "
        f"python={_value(info.get('python'))} "
        f"windows={_value(info.get('windows'))} "
        f"cpus={_value(info.get('cpus'))} "
        f"ram_total={_value(info.get('ram_total_mb'), 'MB')} "
        f"ram_free={_value(info.get('ram_free_mb'), 'MB')} "
        f"ram_load={_value(info.get('ram_load_pct'), '%')} "
        f"power={_value(info.get('power'))} "
        f"data_drive={_value(info.get('drive_type'))} "
        f"data_disk={_value(info.get('disk_kind'))}/{_value(info.get('disk_bus'))} "
        f"data_free={_value(info.get('disk_free_gb'), 'GB')} "
        f"screen_reader_flag={'?' if flag is None else ('on' if flag else 'off')} "
        f"screen_readers={readers}"
    )


# ── Probes (Windows; each returns None when it cannot tell) ────────────────

def _memory():
    """(total MB, free MB, load %) from GlobalMemoryStatusEx."""
    import ctypes

    class _MemoryStatusEx(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    status = _MemoryStatusEx()
    status.dwLength = ctypes.sizeof(_MemoryStatusEx)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None, None, None
    mb = 1024 * 1024
    return (int(status.ullTotalPhys // mb), int(status.ullAvailPhys // mb),
            int(status.dwMemoryLoad))


def _power():
    """"ac", "battery" or None, from GetSystemPowerStatus."""
    import ctypes

    class _PowerStatus(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte),
                    ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong),
                    ("BatteryFullLifeTime", ctypes.c_ulong)]

    status = _PowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return None
    return {0: "battery", 1: "ac"}.get(status.ACLineStatus)


def _screen_reader_flag():
    """Windows' SPI_GETSCREENREADER: set by any screen reader that runs."""
    import ctypes

    flag = ctypes.c_int(0)
    if not ctypes.windll.user32.SystemParametersInfoW(0x0046, 0, ctypes.byref(flag), 0):
        return None
    return bool(flag.value)


def _disk(path):
    """(drive type, "ssd"/"hdd", bus, free GB) for the volume holding *path*."""
    import ctypes
    from ctypes import wintypes

    free_gb = None
    try:
        free_gb = int(shutil.disk_usage(path).free // (1024 ** 3))
    except OSError:
        pass
    drive, _ = os.path.splitdrive(os.path.abspath(path))
    if not drive or not drive.endswith(":"):
        return "network", None, None, free_gb       # a UNC path
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    drive_type = _DRIVE_TYPES.get(kernel32.GetDriveTypeW(drive + "\\"))

    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.HANDLE]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID,
                                         wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                         ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    kernel32.DeviceIoControl.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    # No access rights asked for: the storage property queries need none, so
    # this works without administrator rights.
    handle = kernel32.CreateFileW("\\\\.\\" + drive, 0, 0x1 | 0x2, None, 3, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        return drive_type, None, None, free_gb
    try:
        ioctl_storage_query_property = 0x002D1400
        returned = wintypes.DWORD(0)

        class _Query(ctypes.Structure):
            _fields_ = [("PropertyId", wintypes.DWORD), ("QueryType", wintypes.DWORD),
                        ("Additional", ctypes.c_ubyte * 4)]

        class _SeekPenalty(ctypes.Structure):
            _fields_ = [("Version", wintypes.DWORD), ("Size", wintypes.DWORD),
                        ("IncursSeekPenalty", ctypes.c_ubyte)]

        class _Device(ctypes.Structure):
            _fields_ = [("Version", wintypes.DWORD), ("Size", wintypes.DWORD),
                        ("DeviceType", ctypes.c_ubyte), ("DeviceTypeModifier", ctypes.c_ubyte),
                        ("RemovableMedia", ctypes.c_ubyte), ("CommandQueueing", ctypes.c_ubyte),
                        ("VendorIdOffset", wintypes.DWORD), ("ProductIdOffset", wintypes.DWORD),
                        ("ProductRevisionOffset", wintypes.DWORD),
                        ("SerialNumberOffset", wintypes.DWORD), ("BusType", wintypes.DWORD)]

        kind = bus = None
        query = _Query(7, 0)                      # StorageDeviceSeekPenaltyProperty
        penalty = _SeekPenalty()
        if kernel32.DeviceIoControl(handle, ioctl_storage_query_property,
                                    ctypes.byref(query), ctypes.sizeof(query),
                                    ctypes.byref(penalty), ctypes.sizeof(penalty),
                                    ctypes.byref(returned), None):
            kind = "hdd" if penalty.IncursSeekPenalty else "ssd"
        query = _Query(0, 0)                      # StorageDeviceProperty
        # Only the fixed header is read: the bus type, never the vendor,
        # product or serial strings that follow it.
        device = _Device()
        if kernel32.DeviceIoControl(handle, ioctl_storage_query_property,
                                    ctypes.byref(query), ctypes.sizeof(query),
                                    ctypes.byref(device), ctypes.sizeof(device),
                                    ctypes.byref(returned), None) or ctypes.get_last_error() == 234:
            bus = _BUS_TYPES.get(device.BusType, f"bus{device.BusType}")
        return drive_type, kind, bus, free_gb
    finally:
        kernel32.CloseHandle(handle)


def _file_version(path):
    """"major.minor.build.revision" of an executable, or None."""
    try:
        import win32api

        info = win32api.GetFileVersionInfo(path, "\\")
        ms, ls = info["FileVersionMS"], info["FileVersionLS"]
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    except Exception:
        return None


def _running_screen_readers():
    """["NVDA 2025.3.1.0", ...] for the known screen readers running now."""
    import ctypes
    from ctypes import wintypes

    class _Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Entry)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Entry)]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                    wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    found = {}
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)     # TH32CS_SNAPPROCESS
    if snapshot in (None, wintypes.HANDLE(-1).value):
        return None
    try:
        entry = _Entry()
        entry.dwSize = ctypes.sizeof(entry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            label = SCREEN_READER_PROCESSES.get(entry.szExeFile.lower())
            if label and label not in found:
                found[label] = _process_version(kernel32, entry.th32ProcessID)
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return [f"{label} {version}" if version else label
            for label, version in sorted(found.items())]


def _process_version(kernel32, pid):
    import ctypes
    from ctypes import wintypes

    handle = kernel32.OpenProcess(0x1000, False, pid)   # QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        return _file_version(buffer.value)
    finally:
        kernel32.CloseHandle(handle)


def _safe(probe, *args, default=None):
    try:
        return probe(*args)
    except Exception:
        logging.debug("[environment] probe %s failed", probe.__name__, exc_info=True)
        return default


def collect(data_dir, engine=None, app_version=None):
    """Everything ``environment_line`` writes, as a dict."""
    info = {
        "app_version": app_version,
        "engine": engine,
        "frozen": bool(getattr(sys, "frozen", False)),
        "python": platform.python_version(),
        "cpus": os.cpu_count(),
    }
    if sys.platform != "win32":
        return info
    try:
        version = sys.getwindowsversion()
        info["windows"] = f"{version.major}.{version.minor}.{version.build}"
    except Exception:
        pass
    info["ram_total_mb"], info["ram_free_mb"], info["ram_load_pct"] = _safe(
        _memory, default=(None, None, None))
    info["power"] = _safe(_power)
    info["screen_reader_flag"] = _safe(_screen_reader_flag)
    info["drive_type"], info["disk_kind"], info["disk_bus"], info["disk_free_gb"] = _safe(
        _disk, data_dir, default=(None, None, None, None))
    info["screen_readers"] = _safe(_running_screen_readers)
    return info


def log_in_background(data_dir, engine=None, app_version=None):
    """Write the line from a short-lived worker thread."""
    def _run():
        try:
            logging.info(environment_line(collect(data_dir, engine, app_version)))
        except Exception:
            logging.exception("[environment] could not describe the machine")

    thread = threading.Thread(target=_run, daemon=True, name="environment-report")
    thread.start()
    return thread
