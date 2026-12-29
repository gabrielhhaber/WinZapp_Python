"""Which recorded WinZapp process is still alive, on Linux.

update_coord (client/update_coord.py) records each account process as a
runtime lease (pid + creation time) and uses _default_proc_matches_us() to
avoid treating a reused pid held by another program as a live WinZapp lease.
"""

import logging
import os
import subprocess
import sys


def _process_name(pid):
    """(known, name): executable name(s) of *pid*, (True, '') when there is
    no such process, (False, '') when it cannot be told."""
    try:
        import psutil
        try:
            proc = psutil.Process(int(pid))
            names = {proc.name()}
            try:
                names.add(os.path.basename(proc.exe()))
            except psutil.Error:
                pass
            return True, "|".join(sorted(n for n in names if n))
        except psutil.NoSuchProcess:
            return True, ""
        except psutil.Error:
            return False, ""
    except ImportError:
        pass
    # Zero-dependency Linux fallback via /proc
    proc_dir = f"/proc/{int(pid)}"
    if not os.path.isdir(proc_dir):
        return True, ""
    names = set()
    try:
        with open(os.path.join(proc_dir, "comm"), encoding="utf-8", errors="replace") as fh:
            comm = fh.read().strip()
            if comm:
                names.add(comm)
    except OSError:
        pass
    try:
        exe = os.readlink(os.path.join(proc_dir, "exe"))
        if exe.endswith(" (deleted)"):
            exe = exe[:-10]
        base = os.path.basename(exe)
        if base:
            names.add(base)
    except OSError:
        pass
    if names:
        return True, "|".join(sorted(names))
    try:
        r = subprocess.run(["ps", "-o", "comm=", "-p", str(int(pid))],
                           capture_output=True, text=True, timeout=5)
    except Exception:
        return False, ""
    if r.returncode != 0 and not r.stdout.strip():
        return True, ""
    return True, os.path.basename(r.stdout.strip())


def _expected_names():
    """Executable names a live WinZapp process can have."""
    names = {"winzapp"}
    for path in (sys.executable, os.path.realpath(sys.executable or "")):
        base = os.path.basename(path or "").lower()
        if base:
            names.add(base)
    known, own = _process_name(os.getpid())
    if known and own:
        names.update(n.lower() for n in own.split("|"))
    return names


def matches_us(pid):
    """True / False when *pid* is / is not a WinZapp process; None when it
    cannot be told."""
    known, name = _process_name(pid)
    if not known:
        return None
    if not name:
        return False
    expected = _expected_names()
    return any(n.lower() in expected for n in name.split("|"))


def can_measure():
    """Whether this process can record real process creation times (psutil)."""
    try:
        import psutil
        return psutil.Process(os.getpid()).create_time() > 0
    except Exception:
        return False


def install():
    import update_coord
    update_coord._default_proc_matches_us = matches_us
    logging.debug("[coord_linux] update_coord identifies WinZapp processes by executable")
