"""Starts and stops the neonize bridge for the Neonize connection engine.

The bridge (``neonize_bridge/server.py``) is one process for the whole install,
shared by every account on this machine, like the WPPConnect port is. So:

* the first client to need it starts it (hidden, detached) and writes
  ``bridge.pid``; later clients find the port open and just use it;
* every client registers itself in ``clients/<pid>``; when one leaves it
  prunes the dead ones, and the last one out stops the bridge;
* a bridge the user started by hand has no ``bridge.pid`` and is never stopped.

``bridge.pid`` holds the bridge's pid and, on the next line, when that process
was created: a pid alone could name some other program after a reboot or a
crash, and the last client out would kill it. Without a matching creation time
nothing is killed.

A listener on the port is not trusted just for being there: the client is about
to hand it the bridge's secret. Before using an already-open port the client asks
the bridge's open route ``/winzapp/identity`` who it is and compares the answer
with ``bridge.pid`` (``identity_matches``); a program that merely took port 6300
is refused.

A port taken by something else does not leave the client offline: the bridge is
started on the next free port (``_start_on_free_port``), recorded in
``bridge.port``, where the other accounts of this install find it. Two copies of
WinZapp side by side each get a bridge of their own this way.

Everything that touches the system (is the port open, is the pid alive, when
the process was created, how to spawn, how to kill, what the listener says it
is) is a parameter, so the rules are tested without processes.
"""

import logging
import os
import socket
import subprocess
import sys
import time

from app_paths import global_dir, resource_path
from coord_locks import LockTimeout, neonize_bridge_lock
from core import neonize_bridge_layout

log = logging.getLogger("neonize_bridge")

PORT = 6300
#: the frozen bridge a compiled build ships (PyInstaller names it after the
#: system: an .exe on Windows, a plain executable in the Mac app)
PACKAGED_EXE = "neonize_bridge.exe" if sys.platform == "win32" else "neonize_bridge"
START_TIMEOUT = 60.0          # seconds to wait for the port after spawning
BRIDGE_PID_FILE = "bridge.pid"
#: The port the running bridge was started on, written next to bridge.pid. A
#: bridge from before the port could be chosen has none: it was on PORT.
BRIDGE_PORT_FILE = "bridge.port"
#: Why the last start() returned False, when the cause is the port (NeonizeBridge.failure).
FAIL_PORT_BUSY = "port_busy"      # something that is not our bridge listens on it
FAIL_OTHER_PORT = "other_port"    # our bridge is running, on another port
#: How many ports above the taken one are tried for the bridge.
FALLBACK_PORTS = 50
CLIENTS_DIR = "clients"
EXTRA_PATH_FILE = "path_extra.txt"    # one folder per line, e.g. another ffmpeg
OUTPUT_FILE = "bridge.log"
OUTPUT_LIMIT = 5 * 1024 * 1024   # bytes; past this the next start keeps one older copy
HISTORY_DAYS = "180"
SECRET_FILE = "secret"         # written by the bridge in its data folder


def bridge_dir() -> str:
    """The bridge's folder: inside a compiled install (it ships with WinZapp), or
    ``neonize_bridge/`` of the repository."""
    if getattr(sys, "frozen", False):
        return os.path.abspath(resource_path("neonize_bridge"))
    return os.path.abspath(resource_path("..", "neonize_bridge"))


def is_packaged(bridge: str) -> bool:
    """True for the bridge that ships frozen with a compiled build."""
    return os.path.isfile(os.path.join(bridge, PACKAGED_EXE))


def data_dir(bridge: str) -> str:
    """Where the bridge keeps its sessions and messages (every sub-folder in
    here is a session, so nothing else may live in it). A compiled install keeps
    them with the rest of its data, which updates never replace; a checkout keeps
    them in the bridge's own folder."""
    if is_packaged(bridge):
        return global_dir("neonize_bridge", "data")
    return os.path.join(bridge, "data")


def read_secret(bridge: str) -> str:
    """The bridge's secret (the key the client presents to it), or "" when the
    bridge has not written one: a bridge started by hand with another --folder."""
    try:
        with open(os.path.join(data_dir(bridge), SECRET_FILE), encoding="utf-8") as stream:
            return stream.read().strip()
    except OSError:
        return ""


def run_dir(bridge: str) -> str:
    """Where this feature keeps its own files: the bridge pid, the clients
    using it and the bridge's output."""
    if is_packaged(bridge):
        return global_dir("neonize_bridge", "run")
    return os.path.join(bridge, "run")


def venv_python(bridge: str, platform_name: str = None) -> str:
    """The interpreter of the bridge's own virtualenv (``neonize_bridge/prepare.py``
    makes it, on Windows and, with #900, on macOS)."""
    if (platform_name or sys.platform) == "win32":
        return os.path.join(bridge, ".venv", "Scripts", "python.exe")
    return os.path.join(bridge, ".venv", "bin", "python")


def command(bridge: str, port: int = PORT):
    """The command that starts the bridge, or None if this install has none.
    A compiled build ships ``neonize_bridge/neonize_bridge.exe`` (on the Mac,
    ``neonize_bridge``); from the repository it is the bridge's own virtualenv."""
    packaged = os.path.join(bridge, PACKAGED_EXE)
    if os.path.isfile(packaged):
        return [packaged, "--port", str(port), "--folder", data_dir(bridge),
                "--history-days", HISTORY_DAYS]
    python = venv_python(bridge)
    script = os.path.join(bridge, "server.py")
    if os.path.isfile(python) and os.path.isfile(script):
        return [python, script, "--port", str(port), "--folder",
                data_dir(bridge), "--history-days", HISTORY_DAYS]
    return None


def environment(bridge: str, base_env=None) -> dict:
    """The bridge's environment: ffmpeg on PATH (client/lib, plus the
    folders listed in neonize_bridge/path_extra.txt)."""
    env = dict(os.environ if base_env is None else base_env)
    # A WPPConnect Node started earlier by this process left its installation
    # id here; the bridge must keep reporting an empty one (see
    # is_bridge_identity), or it would be taken for a Node.
    for name in ("WINZAPP_INSTALLATION_ID", "WINZAPP_INSTANCE_ID"):
        env.pop(name, None)
    folders = [resource_path("lib")]
    extra = os.path.join(bridge, EXTRA_PATH_FILE)
    if os.path.isfile(extra):
        with open(extra, encoding="utf-8") as stream:
            folders += [line.strip() for line in stream if line.strip()]
    env["PATH"] = os.pathsep.join(
        [f for f in folders if os.path.isdir(f)] + [env.get("PATH", "")])
    env["PYTHONIOENCODING"] = "utf-8"
    # bridge.log is a file, so Python would hold its output in a buffer: a bridge
    # that hangs would leave the file empty (reported 2026-11-24).
    env["PYTHONUNBUFFERED"] = "1"
    return env


def port_open(port: int = PORT, host: str = "127.0.0.1", timeout=0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# A listening loopback port answered in 11 ms (median) and 15 ms (longest of
# 150 probes): about ten times shorter than this, so it cannot be cut much more.
QUICK_PROBE_SECONDS = 0.15
START_POLL_SECONDS = 0.1


def port_open_quick(port: int = PORT, host: str = "127.0.0.1") -> bool:
    """port_open() for the start of the bridge. Windows tries a refused
    connection again for about 2 s before it reports it, so a probe of a closed
    port lasts its whole timeout, and the start makes several plus one per
    poll. A machine under load can miss a listener with it: where a wrong
    "closed" does harm, NeonizeBridge._confirmed_open() asks again."""
    return port_open(port, host, timeout=QUICK_PROBE_SECONDS)


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform != "win32":
        return _posix_alive(pid)
    import ctypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)   # QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259                        # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _posix_alive(pid: int, waitpid=None, kill=None) -> bool:
    """Off Windows. A bridge this client spawned stays a zombie after it exits
    until it is reaped, and signal 0 still reaches a zombie: the shutdown wait
    would then run out its whole grace and kill a bridge that already closed.
    So a child of ours is reaped first; anyone else's pid answers to signal 0.
    Once reaped here, its Popen's poll() answers 0, not the real exit code:
    read the code before asking whether the pid is alive."""
    waitpid = waitpid or os.waitpid
    kill = kill or os.kill
    try:
        reaped, _status = waitpid(pid, getattr(os, "WNOHANG", 1))
        if reaped == pid:
            return False
    except ChildProcessError:
        pass                    # not our child: signal 0 says whether it runs
    except OSError:
        return False
    try:
        kill(pid, 0)
    except PermissionError:
        return True             # it runs, under another user
    except OSError:
        return False
    return True


def process_created(pid: int) -> str:
    """When the process was created, as a string that only means something
    next to the same pid ("" if it cannot be read). Without it the last client
    out never stops the bridge (``stop`` only kills a pid proven ours)."""
    if pid <= 0:
        return ""
    if sys.platform != "win32":
        return _posix_created(pid)
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)   # QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        created, ignored = wintypes.FILETIME(), wintypes.FILETIME()
        if not kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(ignored),
                                        ctypes.byref(ignored), ctypes.byref(ignored)):
            return ""
        return str((created.dwHighDateTime << 32) | created.dwLowDateTime)
    finally:
        kernel32.CloseHandle(handle)


def _posix_created(pid: int, psutil_module=None) -> str:
    """Off Windows: the creation time psutil reads (the Mac build ships it,
    coord_mac.py), "" when psutil is missing or the process is gone."""
    try:
        if psutil_module is None:
            import psutil as psutil_module
        return repr(psutil_module.Process(pid).create_time())
    except Exception:
        return ""


IDENTITY_TIMEOUT = 3.0


def fetch_identity(port: int = PORT, host: str = "127.0.0.1",
                   timeout: float = IDENTITY_TIMEOUT):
    """What the listener on ``port`` answers at ``/winzapp/identity`` (an open
    route: nothing secret is sent), or None when it does not answer like a
    bridge. Proxies are ignored: this is a loopback call."""
    import requests
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.get(f"http://{host}:{port}/winzapp/identity",
                                   timeout=timeout)
            body = response.json() if response.status_code == 200 else None
    except Exception:
        return None
    return body if isinstance(body, dict) else None


def port_free(port: int, host: str = "127.0.0.1") -> bool:
    """Whether ``port`` can be bound right now."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind((host, port))
        return True
    except OSError:
        return False


def secret_accepted(port: int, secret: str, timeout: float = IDENTITY_TIMEOUT):
    """Whether the bridge on ``port`` takes ``secret`` as its own: True, False
    (it refused it) or None (no clear answer). Loopback, no proxies; the secret
    is never logged."""
    import requests
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.get(f"http://127.0.0.1:{port}/api/{secret}/show-all-sessions",
                                   timeout=timeout)
            if response.status_code == 200:
                return True
            return False if response.status_code in (401, 403) else None
    except Exception:
        return None


def _is_number(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def identity_matches(identity, expected_pid: int) -> bool:
    """Whether the listener's ``/winzapp/identity`` answer is the bridge this
    client expects.

    ``expected_pid`` is the pid ``bridge.pid`` names (0 when there is none to
    trust: a bridge started by hand, or a stale file). With a pid, the listener
    must be that process or its child: on Windows what the client launches (the
    virtualenv's python.exe, the packaged exe) can be a launcher that runs the
    real bridge as a child process, and the bridge reports its parent for that.
    Without one, the best that can be asked is that it answers in the bridge's
    shape. Pure."""
    if not isinstance(identity, dict):
        return False
    pid, parent = identity.get("pid"), identity.get("ppid")
    if not _is_number(identity.get("protocol_version")) or not _is_number(pid):
        return False
    if expected_pid <= 0:
        return True
    return pid == expected_pid or (_is_number(parent) and parent == expected_pid)


def is_bridge_identity(identity) -> bool:
    """Whether a ``/winzapp/identity`` answer is a neonize bridge's rather than a
    WPPConnect Node's. Both answer in the same shape; the Node is started with its
    installation id and the bridge, a process shared by the install, is not
    (neonize_bridge/administration.py). Pure."""
    return (isinstance(identity, dict) and _is_number(identity.get("protocol_version"))
            and not identity.get("installation_id"))


def cmd_is_missing(handle) -> bool:
    """True when this install has no bridge to start (nothing to wait for)."""
    return command(handle.bridge, handle.port) is None


#: How long a Node that is closing may keep the shared port before the bridge gives up.
PORT_FREE_WAIT = 15


def rotate_output(path: str, limit: int = OUTPUT_LIMIT, *,
                  getsize=os.path.getsize, replace=os.replace) -> bool:
    """Keep the bridge's output file from growing forever: past ``limit`` bytes
    it becomes ``<path>.1`` (replacing the previous copy) and the next start
    writes a fresh file. Returns whether it rotated."""
    try:
        if getsize(path) <= limit:
            return False
        replace(path, path + ".1")
    except OSError:                # no file yet, or another program holds it
        return False
    return True


TAIL_LINES = 90      # a stack dump of the hung start (every thread) must fit
TAIL_BYTES = 16384


def output_tail(path: str, lines: int = TAIL_LINES, limit: int = TAIL_BYTES) -> str:
    """The last lines of the bridge's output file ("" when unreadable), so a
    bridge that exits at once leaves its reason in the client's log. Only the
    file's end is read; the log formatter masks phone numbers and tokens."""
    try:
        with open(path, "rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - limit))
            text = stream.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:]).strip()


def machine_summary(environ=None, machine=None) -> str:
    """The CPU architecture as the process sees it, for the log: under x64
    emulation on Windows ARM, PROCESSOR_ARCHITECTURE says AMD64 while
    PROCESSOR_IDENTIFIER and PROCESSOR_ARCHITEW6432 still name the real one."""
    environ = os.environ if environ is None else environ
    if machine is None:
        import platform
        machine = platform.machine()
    return "machine=%s PROCESSOR_ARCHITECTURE=%s PROCESSOR_ARCHITEW6432=%s PROCESSOR_IDENTIFIER=%s" % (
        machine, environ.get("PROCESSOR_ARCHITECTURE", ""),
        environ.get("PROCESSOR_ARCHITEW6432", ""), environ.get("PROCESSOR_IDENTIFIER", ""))


def spawn(cmd, env, cwd, output=None):
    """Start the bridge hidden, its output going to the ``output`` file."""
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    sink = open(output, "ab") if output else subprocess.DEVNULL
    try:
        # Off Windows, its own session: the bridge is shared by every account, so
        # a signal to this client's process group (a Ctrl-C in a development
        # run, a quit) must not reach it; the last client out stops it.
        return subprocess.Popen(
            cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            stdout=sink, stderr=subprocess.STDOUT, creationflags=flags,
            start_new_session=sys.platform != "win32")
    finally:
        if output:
            sink.close()


#: Seconds the bridge gets to close its sessions and databases after a shutdown
#: request before the process is killed.
SHUTDOWN_GRACE = 10.0


def request_shutdown(port: int, secret: str, timeout: float = 15.0) -> bool:
    """Ask the bridge to close its WhatsApp sessions and exit (its authenticated
    ``shutdown`` route). True when it accepted. Loopback, no proxies; the secret
    is never logged."""
    import requests
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.post(f"http://127.0.0.1:{port}/api/{secret}/shutdown",
                                    timeout=timeout)
            return response.status_code == 200
    except Exception as error:
        log.info("neonize bridge shutdown request failed (%s)", type(error).__name__)
        return False


def kill_tree(pid: int):
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                           timeout=10)
        except subprocess.TimeoutExpired:
            log.warning("taskkill of the bridge did not return within 10 s")
    else:
        os.kill(pid, 15)


def _read_pid_file(path: str):
    """(pid, creation stamp) from bridge.pid; (0, "") if unreadable, and an
    empty stamp for a file written without one."""
    try:
        with open(path, encoding="utf-8") as stream:
            lines = stream.read().split()
        return int(lines[0]), (lines[1] if len(lines) > 1 else "")
    except (OSError, ValueError, IndexError):
        return 0, ""


def recorded_bridge_pid(bridge=None, *, alive=None, created=None) -> int:
    """The pid bridge.pid names when that process is still the bridge this
    install started (alive, same creation stamp), else 0.

    The updater asks this as well as the port's listener: the listener is
    found by netstat plus the image path, and a bridge whose path cannot be
    read, or whose port is already shut, was left running and held
    neonize_bridge\\_internal open (xcopy sharing violation)."""
    alive = alive or pid_alive
    created = created or process_created
    try:
        pid, stamp = _read_pid_file(os.path.join(run_dir(bridge or bridge_dir()), BRIDGE_PID_FILE))
        if not pid or not alive(pid):
            return 0
        now = created(pid)
        if stamp and now and now != stamp:
            return 0
        return pid
    except Exception:
        return 0


def _read_port_file(path: str) -> int:
    """The port in bridge.port; PORT when the file is missing or unreadable (a
    bridge started before the port could be chosen)."""
    try:
        with open(path, encoding="utf-8") as stream:
            port = int(stream.read().strip())
        return port if 0 < port < 65536 else PORT
    except (OSError, ValueError):
        return PORT


def running_port(configured: int, bridge: str = None) -> int:
    """Where this install's bridge is: the port it recorded when one of ours is
    running (it may have moved off a taken one), else ``configured``."""
    bridge = bridge or bridge_dir()
    if not recorded_bridge_pid(bridge):
        return configured
    return _read_port_file(os.path.join(run_dir(bridge), BRIDGE_PORT_FILE))


def own_node_listeners(port: int) -> list:
    """PIDs listening on *port* that run WinZapp's own node.exe."""
    from update_node_kill import own_node_pids
    return own_node_pids(port, (resource_path("node", "node.exe"),))


def other_node_users(my_pid: int) -> list:
    """The live WinZapp processes, other than *my_pid*, that hold a Node lease
    (node_coord): an account still on WPPConnect may be using that Node."""
    import node_coord
    import update_coord
    leases = node_coord.live_node_leases(global_dir(), is_alive=update_coord.lease_alive)
    return [lease for lease in leases
            if lease.get("_corrupt") or lease.get("pid") != my_pid]


class NeonizeBridge:
    """One client's handle on the shared bridge."""

    def __init__(self, bridge=None, port=PORT, *, is_open=port_open_quick,
                 alive=pid_alive, created=process_created, rotate=rotate_output,
                 start_process=spawn, kill=kill_tree, sleep=time.sleep, clock=time.monotonic, my_pid=None,
                 lock=neonize_bridge_lock, identity=fetch_identity, shutdown=request_shutdown,
                 node_listeners=own_node_listeners, node_users=other_node_users,
                 confirm_open=None, is_free=port_free, accepted=secret_accepted):
        self.bridge = bridge or bridge_dir()
        self._node_listeners, self._node_users = node_listeners, node_users
        self._shutdown = shutdown
        self.port = port
        self._is_open, self._alive = is_open, alive
        # The full probe confirms "closed" where a miss does harm; only the
        # quick default needs one (a probe a test injects is exact).
        self._confirm_open = confirm_open or (port_open if is_open is port_open_quick else None)
        self._created, self._rotate = created, rotate
        self._spawn, self._kill = start_process, kill
        self._sleep, self._clock = sleep, clock
        self._lock = lock
        self._identity = identity
        self._is_free, self._accepted = is_free, accepted
        #: The port start() gave up on when it started the bridge on another one.
        self.moved_from = 0
        self.pid = my_pid or os.getpid()
        self.proc = None
        #: Set by start() when it returns False because of the port: FAIL_PORT_BUSY
        #: or FAIL_OTHER_PORT ("" for any other cause); running_port is the port
        #: our own bridge is on for the second.
        self.failure = ""
        self.running_port = 0

    # -- files
    @property
    def _pid_file(self):
        return os.path.join(run_dir(self.bridge), BRIDGE_PID_FILE)

    @property
    def _port_file(self):
        return os.path.join(run_dir(self.bridge), BRIDGE_PORT_FILE)

    @property
    def _clients(self):
        return os.path.join(run_dir(self.bridge), CLIENTS_DIR)

    def _register(self):
        os.makedirs(self._clients, exist_ok=True)
        with open(os.path.join(self._clients, str(self.pid)), "w") as stream:
            stream.write(str(self.pid))

    def _live_clients(self):
        """Pids of the clients still running, pruning the dead ones."""
        live = []
        try:
            names = os.listdir(self._clients)
        except OSError:
            return live
        for name in names:
            path = os.path.join(self._clients, name)
            pid = int(name) if name.isdigit() else 0
            if pid == self.pid:
                continue
            if self._alive(pid):
                live.append(pid)
            else:
                try:
                    os.remove(path)
                except OSError:
                    pass
        return live

    def _expected_bridge_pid(self) -> int:
        """The pid ``bridge.pid`` names, if it can still be believed: the process
        is alive and (where the creation time can be read) it is the one that was
        recorded. 0 means there is no bridge of ours to compare with."""
        pid, stamp = _read_pid_file(self._pid_file)
        if not pid or not self._alive(pid):
            return 0
        now = self._created(pid)
        if stamp and now and now != stamp:
            return 0
        return pid

    def _listener_is_the_bridge(self, expected_pid=None) -> bool:
        """The port is open: is what listens on it the bridge, before the
        client sends it the secret? ``expected_pid`` is the process this client
        just spawned; otherwise the one ``bridge.pid`` names. Logs only the
        verdict, never what the listener said."""
        if expected_pid is None:
            expected_pid = self._expected_bridge_pid()
        try:
            answer = self._identity(self.port)
        except Exception:
            answer = None
        self._last_answer_was_a_node = (
            isinstance(answer, dict) and identity_matches(answer, 0)
            and not is_bridge_identity(answer))
        if identity_matches(answer, expected_pid) and not self._last_answer_was_a_node:
            secret = read_secret(self.bridge) if expected_pid <= 0 else ""
            accepted = self._accepted(self.port, secret) if secret else False
            if expected_pid <= 0 and accepted is None:
                # It may be ours, busy: neither use it nor start another bridge
                # on the same data. The next attempt asks again.
                log.error("port %s: the bridge there did not say whether it is this "
                          "install's", self.port)
                return False
            if expected_pid <= 0 and not accepted:
                # A bridge of the right shape that this install never started and
                # whose secret it does not hold: another WinZapp install's (two
                # folders sharing the port). Using it would answer 401 to everything.
                log.error("port %s is held by the neonize bridge of another WinZapp "
                          "installation (this one has no secret for it); refusing to use it",
                          self.port)
                self.failure = FAIL_PORT_BUSY
                return False
            return True
        log.error("port %s is taken by a program that is not the neonize bridge "
                  "(answer type: %s); refusing to use it", self.port, type(answer).__name__)
        self.failure = FAIL_PORT_BUSY
        return False

    def _migrate_legacy_layout(self):
        """Renames folders written under the old names. A bridge of an older
        WinZapp that is still running (verified like bridge.pid is) is stopped first
        when no old client uses it; otherwise nothing is renamed."""
        pid, stamp = _read_pid_file(neonize_bridge_layout.legacy_pid_file(self.bridge))
        running = False
        if pid and self._alive(pid):
            now = self._created(pid)
            running = not (stamp and now and now != stamp)    # else the pid was reused
        # only a pid whose creation time is proven ours is ever killed
        verified = running and bool(stamp) and bool(now)
        if running and verified:
            clients = neonize_bridge_layout.legacy_clients_dir(self.bridge)
            try:
                names = os.listdir(clients)
            except OSError:
                names = []
            if not any(n.isdigit() and int(n) != self.pid and self._alive(int(n)) for n in names):
                self._kill(pid)
                running = False
        neonize_bridge_layout.migrate(self.bridge, running)

    def _stop_sibling_bridge(self) -> bool:
        """Before an older install's sessions are moved: True when no bridge of it
        is left running. One whose creation time is proven ours and that no old
        client uses is stopped; one that cannot be verified, or that a client
        still uses, is left alone (and the move is not attempted)."""
        sibling = neonize_bridge_layout.sibling_bridge(self.bridge)
        for pid_file, clients in neonize_bridge_layout.sibling_runtime(sibling):
            pid, stamp = _read_pid_file(pid_file)
            if not pid or not self._alive(pid):
                continue
            now = self._created(pid)
            if stamp and now and now != stamp:
                continue                       # the pid was reused by another program
            if not (stamp and now):
                return False                   # alive, but not provably ours
            try:
                names = os.listdir(clients)
            except OSError:
                names = []
            if any(n.isdigit() and int(n) != self.pid and self._alive(int(n)) for n in names):
                return False
            self._kill(pid)
        return True

    def _adopt_sibling_data(self) -> str:
        if not neonize_bridge_layout.sibling_has_data(self.bridge):
            return ""
        return neonize_bridge_layout.adopt_sibling_data(
            self.bridge, data_dir(self.bridge), sibling_running=not self._stop_sibling_bridge())

    # -- life cycle
    def _join_running(self) -> bool:
        """Use this install's bridge where it already is, when that is not
        ``self.port``: it moved off a taken port, or the fixed port in Settings >
        Advanced changed while another account kept it up. One recorded there
        that does not answer yet is being started by another account, which
        holds the start lock until it does: wait for it."""
        if self._join_now():
            return True
        if not self._expected_bridge_pid() or _read_port_file(self._port_file) == self.port:
            return False
        try:
            with self._lock(run_dir(self.bridge)):
                return self._join_now()
        except LockTimeout:
            log.error("neonize bridge start: another client held the start lock too long")
            return False

    def _join_now(self) -> bool:
        if not self._expected_bridge_pid():
            return False
        wanted, running = self.port, _read_port_file(self._port_file)
        if running == wanted:
            return False
        self.port = running
        if self._confirmed_open() and self._listener_is_the_bridge():
            return True
        self.port, self.failure = wanted, ""
        return False

    def _start_on_free_port(self, cmd) -> bool:
        """``self.port`` is taken by something else: start the bridge on the next
        free one. Never while a bridge of this install is alive, which would put
        two bridges on the same data."""
        if cmd is None:
            return False
        taken = self.port
        os.makedirs(data_dir(self.bridge), exist_ok=True)
        try:
            with self._lock(run_dir(self.bridge)):
                if self._join_now():           # another account moved it first
                    self.failure = ""
                    return True
                if self._expected_bridge_pid():
                    return False
                for port in range(taken + 1, min(taken + 1 + FALLBACK_PORTS, 65536)):
                    # bind first (instant), then a probe for a listener on
                    # another address, which the bind can miss
                    if not self._is_free(port) or self._is_open(port):
                        continue
                    log.warning("port %s is taken; starting the neonize bridge on port %s",
                                taken, port)
                    self.port, self.failure = port, ""
                    if self._spawn_and_wait(command(self.bridge, port)):
                        self.moved_from = taken
                        return True
                    # it did not come up: that, not the taken port, is the problem
                    self.port, self.failure = taken, ""
                    return False
        except LockTimeout:
            log.error("neonize bridge start: another client held the start lock too long")
        self.port, self.failure = taken, FAIL_PORT_BUSY
        return False

    def start(self) -> bool:
        """Make sure the bridge answers on ``self.port``, which changes when
        this install's bridge is, or has to be, on another one. False if it
        could not be started (no bridge in this install, or it never came up)."""
        self.failure, self.moved_from = "", 0
        cmd = command(self.bridge, self.port)
        # Folders written under the old names are renamed first (only while no bridge runs).
        self._migrate_legacy_layout()
        if is_packaged(self.bridge):
            # Under the start lock: two accounts starting at login must not both try.
            try:
                os.makedirs(run_dir(self.bridge), exist_ok=True)
                with self._lock(run_dir(self.bridge)):
                    adopted = self._adopt_sibling_data()
            except LockTimeout:
                log.error("neonize bridge start: another client held the start lock too long")
                return False
            if adopted == "failed":
                log.error("neonize bridge not started: its data could not be moved into this "
                          "install; starting now would ask for pairing again")
                return False
        if neonize_bridge_layout.stranded(self.bridge):
            log.error("neonize bridge not started: its data folder could not be renamed; "
                      "starting now would ask for pairing again")
            return False
        # Before anything is written: an install with no bridge (a packaged
        # build without one) must not leave client files behind.
        if cmd is None and not self._confirmed_open():
            log.error("no neonize bridge to start in %s", self.bridge)
            return False
        self._register()
        os.makedirs(run_dir(self.bridge), exist_ok=True)
        if self._join_running():
            return True
        if self._start_on_this_port(cmd):
            return True
        return self.failure == FAIL_PORT_BUSY and self._start_on_free_port(cmd)

    def _start_on_this_port(self, cmd) -> bool:
        if self._is_open(self.port):
            if self._listener_is_the_bridge():
                return True
            if not self._port_frees_up():
                return False
        elif self._expected_bridge_pid():
            # Our own bridge is running but not on this port (the fixed port in
            # Settings > Advanced was changed while another account kept it up).
            # Starting a second one would put two bridges on the same data.
            running = _read_port_file(self._port_file)
            if running != self.port:
                self.failure, self.running_port = FAIL_OTHER_PORT, running
                log.error("the neonize bridge of this install is running on port %s, not "
                          "on %s; not starting a second one (close every WinZapp window "
                          "to move it)", running, self.port)
                return False
        os.makedirs(data_dir(self.bridge), exist_ok=True)
        os.makedirs(run_dir(self.bridge), exist_ok=True)
        # Two accounts starting together (at login) must not both find the port
        # closed and spawn: the loser fails to bind, bridge.pid may name the dead
        # one, and the last client out then never stops the real bridge.
        try:
            for attempt in (1, 2):
                with self._lock(run_dir(self.bridge)):
                    # while this one waited, another account may have started
                    # the bridge elsewhere
                    if self._join_now():
                        return True
                    if not self._confirmed_open():
                        return self._spawn_and_wait(cmd)
                    if self._listener_is_the_bridge():  # the other client got there first
                        return True
                # Something else holds the port and the quick probe above missed
                # it. A Node that is closing gets the same wait as when it is
                # seen at once, outside the lock, and then one more try.
                if attempt == 2 or not self._port_frees_up():
                    return False
        except LockTimeout:
            log.error("neonize bridge start: another client held the start lock too long")
        return False

    def _confirmed_open(self) -> bool:
        """Whether the port is open, where a wrong "closed" costs a second bridge
        (or a start while the Node still holds the port): the quick probe can
        miss a listener that is slow to answer, so "closed" is confirmed with the
        full probe."""
        if self._is_open(self.port):
            return True
        return bool(self._confirm_open and self._confirm_open(self.port))

    def _port_frees_up(self) -> bool:
        """The port is held by a WPPConnect Node (the other engine, still closing
        after a switch or a restart): give it a while to let go, then start the
        bridge. A listener that is anything else is not waited for."""
        if not getattr(self, "_last_answer_was_a_node", False) or cmd_is_missing(self):
            return False
        log.info("port %s is held by a WPPConnect Node; waiting for it to close", self.port)
        if self._waited_port_free():
            return True
        if self._stop_orphan_node():
            return True
        log.error("port %s is still held by a WPPConnect Node; the neonize bridge cannot start", self.port)
        self.failure = FAIL_PORT_BUSY
        return False

    def _waited_port_free(self) -> bool:
        deadline = self._clock() + PORT_FREE_WAIT
        while self._clock() < deadline:
            if not self._confirmed_open():
                return True
            self._sleep(0.5)
        return False

    def _stop_orphan_node(self) -> bool:
        """The Node did not let go: when it is WinZapp's own node.exe and no
        other WinZapp process uses it (node leases), it is the leftover of a
        run that closed without stopping it, and nothing else ever will
        (reported 2026-11-12: switching to Neonize after a run that ended
        abruptly failed with "could not start the Neonize bridge", and the
        client then paired a new WPPConnect session on that Node). Stopped,
        the bridge starts. Another account's Node is never touched."""
        try:
            users = self._node_users(self.pid)
            pids = self._node_listeners(self.port) if not users else []
        except Exception:
            log.exception("port %s: could not tell whose Node holds it", self.port)
            return False
        if users:
            log.info("port %s: the WPPConnect Node is used by %d other WinZapp process(es); "
                     "left running", self.port, len(users))
            return False
        if not pids:
            log.info("port %s: the program holding it is not WinZapp's own Node; left running",
                     self.port)
            return False
        log.warning("port %s: stopping WinZapp's leftover WPPConnect Node (pid %s), "
                    "used by no running WinZapp", self.port, ", ".join(map(str, pids)))
        for pid in pids:
            try:
                self._kill(pid)
            except Exception:
                log.exception("stopping the leftover Node %s failed", pid)
        return self._waited_port_free()

    def _spawn_and_wait(self, cmd) -> bool:
        output = os.path.join(run_dir(self.bridge), OUTPUT_FILE)
        self._rotate(output)
        self.proc = self._spawn(cmd, environment(self.bridge), self.bridge, output)
        with open(self._pid_file, "w", encoding="utf-8") as stream:
            stream.write(f"{self.proc.pid}\n{self._created(self.proc.pid)}")
        try:
            with open(self._port_file, "w", encoding="utf-8") as stream:
                stream.write(str(self.port))
        except OSError:
            log.warning("could not record the bridge's port (%s)", self.port)
        deadline = self._clock() + START_TIMEOUT
        while self._clock() < deadline:
            if self._is_open(self.port):
                # Our process may have lost the bind to a program that took the
                # port meanwhile: the port is open, but not with our bridge.
                if self.proc.poll() is not None:
                    log.error("neonize bridge exited with code %s but port %s is open "
                              "(taken by another program)", self.proc.returncode, self.port)
                    self.failure = FAIL_PORT_BUSY
                    return False
                if not self._listener_is_the_bridge(self.proc.pid):
                    return False
                log.info("neonize bridge up on port %s (pid %s)", self.port, self.proc.pid)
                return True
            if self.proc.poll() is not None:
                log.error("neonize bridge exited early with code %s (%s); end of its output:\n%s",
                          self.proc.returncode, machine_summary(),
                          output_tail(output) or "(empty or unreadable)")
                return False
            self._sleep(START_POLL_SECONDS)
        log.error("neonize bridge did not open port %s in time (still running: %s) (%s); "
                  "end of its output:\n%s", self.port, self.proc.poll() is None,
                  machine_summary(), output_tail(output) or "(empty or unreadable)")
        return False

    def stop(self) -> bool:
        """Leave. The last client out stops a bridge this feature started.
        Returns whether the bridge was stopped."""
        try:
            os.remove(os.path.join(self._clients, str(self.pid)))
        except OSError:
            pass
        if self._live_clients():
            return False
        bridge_pid, stamp = _read_pid_file(self._pid_file)
        if not bridge_pid or not self._alive(bridge_pid):
            return False
        now = self._created(bridge_pid)
        if not stamp or not now:
            log.warning("neonize bridge pid %s not verified, left running", bridge_pid)
            return False
        if now != stamp:               # the pid now belongs to another program
            log.info("neonize bridge pid %s was reused, nothing to stop", bridge_pid)
            try:
                os.remove(self._pid_file)
            except OSError:
                pass
            return False
        graceful = self._ask_to_exit(bridge_pid)
        if not graceful:
            self._kill(bridge_pid)
        try:
            os.remove(self._pid_file)
        except OSError:
            pass
        log.info("neonize bridge stopped (pid %s, %s)", bridge_pid,
                 "on its own" if graceful else "killed")
        return True

    def _ask_to_exit(self, bridge_pid: int) -> bool:
        """Let the bridge close its sessions and databases itself: a kill in the
        middle of a write can leave the encryption state behind what the other
        side saw. True when the process is gone within SHUTDOWN_GRACE seconds."""
        secret = read_secret(self.bridge)
        # where the bridge is, which this handle may not know (its start failed,
        # or another account moved the bridge since)
        if not secret or not self._shutdown(_read_port_file(self._port_file), secret):
            return False
        deadline = self._clock() + SHUTDOWN_GRACE
        while self._clock() < deadline:
            if not self._alive(bridge_pid):
                return True
            self._sleep(0.25)
        log.warning("neonize bridge pid %s did not exit in %s s after the shutdown request",
                    bridge_pid, SHUTDOWN_GRACE)
        return not self._alive(bridge_pid)
