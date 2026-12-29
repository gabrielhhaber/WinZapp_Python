"""Stop WinZapp's Node server on quit, as the Windows build does.

_stop_wpp_server() ends with `taskkill /F /T` on Windows. On Linux it finds
the port listener through /proc/net/tcp{,6} (falling back to ss/lsof), walks
the process tree via /proc (falling back to pgrep -P), and after upstream's
graceful shutdown has flushed and released the WhatsApp profile, stops that
process and its children cleanly.
"""

import logging
import os
import re
import signal
import subprocess
import time


def _parse_proc_net_tcp_inodes(content, port):
    """Return socket inodes listening on *port* from /proc/net/tcp{,6} text."""
    target_hex = f"{int(port):04X}"
    inodes = set()
    for line in (content or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) < 10:
            continue
        local_addr = parts[1]
        state = parts[3]
        # 0A == TCP_LISTEN
        if state != "0A":
            continue
        _, _, hex_port = local_addr.rpartition(":")
        if hex_port.upper() == target_hex:
            inode = parts[9]
            if inode.isdigit() and inode != "0":
                inodes.add(inode)
    return inodes


def _find_pid_by_proc(port):
    inodes = set()
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(path, encoding="utf-8") as fh:
                inodes.update(_parse_proc_net_tcp_inodes(fh.read(), port))
        except OSError:
            continue
    if not inodes:
        return None
    targets = {f"socket:[{inode}]" for inode in inodes}
    try:
        entries = os.listdir("/proc")
    except OSError:
        return None
    for entry in entries:
        if not entry.isdigit():
            continue
        fd_dir = os.path.join("/proc", entry, "fd")
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        for fd in fds:
            try:
                if os.readlink(os.path.join(fd_dir, fd)) in targets:
                    return int(entry)
            except OSError:
                continue
    return None


def _parse_ss_pid(output):
    match = re.search(r"\bpid=(\d+)\b", output or "")
    return int(match.group(1)) if match else None


def find_pid_listening_on_port(self, port, timeout=10):
    pid = _find_pid_by_proc(port)
    if pid is not None:
        return pid
    t = min(5, timeout)
    try:
        out = subprocess.run(
            ["ss", "-ltnp", f"sport = :{int(port)}"],
            capture_output=True, text=True, timeout=t,
        ).stdout
        pid = _parse_ss_pid(out)
        if pid is not None:
            return pid
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{int(port)}", "-sTCP:LISTEN", "-t"],
            capture_output=True, text=True, timeout=t,
        ).stdout
        pids = [int(p) for p in out.split() if p.isdigit()]
        return pids[0] if pids else None
    except Exception:
        return None


def _children_from_proc(pid):
    path = f"/proc/{pid}/task/{pid}/children"
    try:
        with open(path, encoding="utf-8") as fh:
            return [int(p) for p in fh.read().split() if p.isdigit()]
    except OSError:
        return None


def _descendants(pid):
    out, todo, seen = [], [pid], {pid}
    while todo:
        p = todo.pop()
        kids = _children_from_proc(p)
        if kids is None:
            try:
                raw = subprocess.run(["pgrep", "-P", str(p)], capture_output=True,
                                     text=True, timeout=5).stdout.split()
                kids = [int(k) for k in raw if k.isdigit()]
            except Exception:
                kids = []
        for k in kids:
            if k not in seen:
                seen.add(k)
                out.append(k)
                todo.append(k)
    return out


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def kill_tree(pid, grace=0.0):
    """Stop *pid* and its descendants (the Linux equivalent of taskkill /F /T)."""
    tree = [pid] + _descendants(pid)
    for p in reversed(tree):
        try:
            os.kill(p, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline and any(_alive(p) for p in tree):
        time.sleep(0.1)
    for p in tree:
        if _alive(p):
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass


def owns_port_listener(window):
    """Whether the listener on this account's port is its own bundled Node."""
    from core.profile_recovery import profile_is_local
    return profile_is_local(window)


def install():
    from main_window import wpp_server
    cls = wpp_server.WppServerMixin
    cls._find_pid_listening_on_port = find_pid_listening_on_port
    orig_stop = cls._stop_wpp_server

    def stop(self, *args, **kwargs):
        if getattr(self, "_linux_server_stopped", False):
            logging.info("[server_linux] server already stopped — skipping the second teardown")
            return None
        pid = None
        if owns_port_listener(self):
            proc = getattr(self, "wpp_process", None)
            pid = proc.pid if proc is not None and proc.poll() is None else None
            pid = pid or find_pid_listening_on_port(self, getattr(self, "wpp_port", 6300))
        try:
            return orig_stop(self, *args, **kwargs)
        finally:
            self._linux_server_stopped = True
            if pid and _alive(pid):
                logging.info("[server_linux] stopping Node pid %s and its children", pid)
                kill_tree(pid)

    cls._stop_wpp_server = stop
