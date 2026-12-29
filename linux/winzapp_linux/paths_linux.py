"""Where the Linux build keeps things (XDG Base Directory specification).

When frozen (standalone PyInstaller bundle or Flatpak), writable data must
never live beside the read-only executable (e.g. /app/share/winzapp inside a
Flatpak sandbox or /opt/winzapp). Instead:

  $XDG_DATA_HOME/WinZapp/data/          accounts, messages, session
  $XDG_DATA_HOME/WinZapp/runtime/api    WPPConnect server
  $XDG_DATA_HOME/WinZapp/runtime/node   Node.js
  $XDG_STATE_HOME/WinZapp/              logs outside account folders

The bundle carries its read-only runtime in <base>/runtime with a STAMP file.
At launch, if the installed runtime stamp differs, the bundled runtime is
copied into $XDG_DATA_HOME/WinZapp/runtime using reflink copies when supported
(Btrfs/XFS/ZFS), preserving server-writable folders and the downloaded browser
cache (pruned to versions the new runtime pins). Old runtimes are moved aside
and deleted in the background. Dev runs (linux/launcher.py) keep upstream's
behaviour.
"""

import glob
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import uuid


def _xdg_dir(env_var, fallback_rel):
    base = os.environ.get(env_var, "").strip()
    if base and os.path.isabs(base):
        return base
    return os.path.expanduser(fallback_rel)


def data_base_dir():
    return os.path.join(_xdg_dir("XDG_DATA_HOME", "~/.local/share"), "WinZapp")


def state_base_dir():
    return os.path.join(_xdg_dir("XDG_STATE_HOME", "~/.local/state"), "WinZapp")


def config_base_dir():
    return os.path.join(_xdg_dir("XDG_CONFIG_HOME", "~/.config"), "WinZapp")


SUPPORT = data_base_dir()
RUNTIME = os.path.join(SUPPORT, "runtime")
_RUNTIME_PARTS = ("api", "node")
STAMP = "STAMP"
KEEP_IN_API = ("log", "uploads", "WhatsAppImages", "wppconnect_tokens", "tokens", "userDataDir")
BRIDGE_FOLDER = "neonize_bridge"


def is_flatpak():
    """True when running inside a Flatpak sandbox."""
    return bool(os.environ.get("FLATPAK_ID")) or os.path.exists("/.flatpak-info")


def _bundle_roots():
    roots = []
    if hasattr(sys, "_MEIPASS"):
        meipass = os.path.abspath(sys._MEIPASS)
        roots.append(meipass)
        roots.append(os.path.dirname(meipass))
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        if exe_dir not in roots:
            roots.append(exe_dir)
    if is_flatpak():
        roots.append("/app/share/winzapp")
    return roots


def bundled_resource(*parts):
    """Locate a read-only resource bundled alongside the frozen/Flatpak app."""
    for root in _bundle_roots():
        candidate = os.path.join(root, *parts)
        if os.path.exists(candidate):
            return candidate
    return None


def bundled_runtime():
    for root in _bundle_roots():
        path = os.path.join(root, "runtime")
        if os.path.isfile(os.path.join(path, STAMP)):
            return path
    return None


def _read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return None


def _clone_tree(src, dst):
    """Copy a directory tree using copy-on-write reflinks when the filesystem
    supports them (Btrfs, XFS, ZFS), falling back to shutil.copytree."""
    if os.path.exists(dst):
        shutil.rmtree(dst, ignore_errors=True)
    cp = shutil.which("cp")
    if cp:
        r = subprocess.run([cp, "--reflink=auto", "-r", "--preserve=mode,links", src, dst],
                           capture_output=True)
        if r.returncode == 0:
            return
        if os.path.exists(dst):
            shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, symlinks=True)


def _rm_detached(path):
    return subprocess.Popen(["rm", "-rf", path], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)


def _discard(path, runtime):
    """Rename *path* out of the way immediately and delete it in the background."""
    trash = f"{runtime}.trash-{uuid.uuid4().hex}"
    try:
        os.rename(path, trash)
    except FileNotFoundError:
        return None
    except OSError:
        shutil.rmtree(path, ignore_errors=True)
        return None
    return _rm_detached(trash)


def _sweep_trash(runtime):
    for trash in glob.glob(glob.escape(runtime) + ".trash-*"):
        _rm_detached(trash)


_BROWSER_PRODUCTS = ("chrome-headless-shell", "chrome")
_BROWSER_BUILD = re.compile(r"[a-z0-9_]+-(\d+(?:\.\d+){3})")


def pinned_browser_versions(api_dir):
    """{product: {versions}} requested by puppeteer-core inside *api_dir*."""
    pins = {}
    patterns = (
        os.path.join(api_dir, "node_modules", "puppeteer-core", "lib", "cjs", "puppeteer", "revisions.js"),
        os.path.join(api_dir, "node_modules", "*", "node_modules", "puppeteer-core", "lib", "cjs", "puppeteer", "revisions.js"),
        os.path.join(api_dir, "node_modules", "@*", "*", "node_modules", "puppeteer-core", "lib", "cjs", "puppeteer", "revisions.js"),
    )
    for pattern in patterns:
        for revisions in glob.glob(pattern):
            text = _read(revisions) or ""
            for product in _BROWSER_PRODUCTS:
                m = re.search(rf"""['"]?{re.escape(product)}['"]?\s*:\s*['"](\d+(?:\.\d+){{3}})['"]""", text)
                if m:
                    pins.setdefault(product, set()).add(m.group(1))
    return pins


def _carry_browser_cache(old_api, new_api, runtime):
    """Preserve downloaded Puppeteer browser builds across runtime updates,
    discarding versions no longer pinned by the new runtime."""
    old_cache, new_cache = os.path.join(old_api, ".cache"), os.path.join(new_api, ".cache")
    if os.path.isdir(old_cache):
        if not os.path.exists(new_cache):
            os.rename(old_cache, new_cache)
        else:
            for product in os.listdir(old_cache):
                src_dir = os.path.join(old_cache, product)
                if not os.path.isdir(src_dir) or os.path.islink(src_dir):
                    continue
                for name in os.listdir(src_dir):
                    dst = os.path.join(new_cache, product, name)
                    if not os.path.lexists(dst):
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        os.rename(os.path.join(src_dir, name), dst)
    if not os.path.isdir(new_cache):
        return
    pins = pinned_browser_versions(new_api)
    for product in _BROWSER_PRODUCTS:
        product_dir = os.path.join(new_cache, product)
        if product not in pins or not os.path.isdir(product_dir) or os.path.islink(product_dir):
            continue
        for name in os.listdir(product_dir):
            m = _BROWSER_BUILD.fullmatch(name)
            path = os.path.join(product_dir, name)
            if m and m.group(1) not in pins[product] and os.path.isdir(path):
                logging.info("[paths_linux] dropping %s %s: the runtime pins %s",
                             product, name, ", ".join(sorted(pins[product])))
                _discard(path, runtime)


def executable_of(pid):
    """Full path of the executable process *pid* runs (/proc/<pid>/exe), or None."""
    try:
        return os.readlink(f"/proc/{int(pid)}/exe")
    except (OSError, ValueError):
        return None


def runtime_node_pids(node_path):
    """This user's processes whose executable IS *node_path* (via /proc)."""
    want = os.path.realpath(node_path)
    uid = os.getuid()
    own = os.getpid()
    pids = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid == own:
            continue
        try:
            if os.stat(f"/proc/{pid}").st_uid != uid:
                continue
            exe = executable_of(pid)
        except OSError:
            continue
        if exe:
            # Handle deleted executables ("... (deleted)") after an upgrade
            cleaned = exe[:-10] if exe.endswith(" (deleted)") else exe
            if os.path.realpath(cleaned) == want:
                pids.append(pid)
    return pids


def _stop_stale_node(node_path=None, grace=3.0):
    """Stop any Node left running from the runtime being replaced."""
    import time
    node_path = node_path or os.path.join(RUNTIME, "node", "node")
    pids = runtime_node_pids(node_path)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + grace
    while pids and time.monotonic() < deadline:
        time.sleep(0.1)
        pids = [pid for pid in pids if pid in runtime_node_pids(node_path)]
    for pid in pids:
        logging.warning("[paths_linux] stale Node %s ignored SIGTERM; killing it", pid)
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def sync_runtime(bundle=None, runtime=None):
    """Install the bundled runtime if its STAMP differs from the installed one.
    Returns True when it installed or replaced the runtime."""
    bundle = bundle or bundled_runtime()
    if not bundle:
        return False
    runtime = runtime or RUNTIME
    import fcntl
    os.makedirs(os.path.dirname(runtime), exist_ok=True)
    with open(runtime + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _sweep_trash(runtime)
        return _sync_locked(bundle, runtime)


def _sync_locked(bundle, runtime):
    want = _read(os.path.join(bundle, STAMP))
    if want and _read(os.path.join(runtime, STAMP)) == want:
        return False
    logging.info("[paths_linux] installing bundled runtime %s", want)
    _stop_stale_node(os.path.join(runtime, "node", "node"))
    new, old = runtime + ".new", runtime + ".old"
    for p in (new, old):
        if os.path.lexists(p):
            _discard(p, runtime)
    os.makedirs(os.path.dirname(runtime), exist_ok=True)
    _clone_tree(bundle, new)
    for name in KEEP_IN_API:
        src = os.path.join(runtime, "api", name)
        if os.path.exists(src):
            dst = os.path.join(new, "api", name)
            if os.path.exists(dst):
                shutil.rmtree(dst, ignore_errors=True)
            os.rename(src, dst)
    if os.path.isdir(os.path.join(runtime, "api")):
        try:
            _carry_browser_cache(os.path.join(runtime, "api"), os.path.join(new, "api"), runtime)
        except OSError:
            logging.exception("[paths_linux] could not carry the browser cache over")
    if os.path.exists(runtime):
        os.rename(runtime, old)
    os.rename(new, runtime)
    _discard(old, runtime)
    return True


def restore_library_path(environ):
    """Give child processes the user's LD_LIBRARY_PATH back. PyInstaller puts
    the bundle's folder first in it, and a system ffmpeg or xdg-open would load
    the bundled libraries. This process is unaffected: the loader read the
    variable when it started.

    A child that is this same program (another account, the transcription
    worker) would take the variable as already set by its parent, so it is told
    to start as a new instance and set its own."""
    original = environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if original:
        environ["LD_LIBRARY_PATH"] = original
    else:
        environ.pop("LD_LIBRARY_PATH", None)
    environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"


def install():
    if not getattr(sys, "frozen", False):
        return
    restore_library_path(os.environ)
    import app_paths

    support = data_base_dir()
    runtime = os.path.join(support, "runtime")
    orig_resource_path = app_paths.resource_path

    def resource_path(*parts):
        if parts and parts[0] in _RUNTIME_PARTS:
            return os.path.join(runtime, *parts)
        if parts and parts[0] == BRIDGE_FOLDER:
            found = bundled_resource(*parts)
            if found:
                return found
        return orig_resource_path(*parts)

    def writable_base_dir():
        os.makedirs(support, exist_ok=True)
        return support

    app_paths.resource_path = resource_path
    app_paths._writable_base_dir = writable_base_dir

    try:
        from platform_utils import paths as pu_paths
        if hasattr(sys, "_MEIPASS"):
            pu_paths.embedded_data_path = lambda: sys._MEIPASS
    except Exception:
        pass

    try:
        sync_runtime(runtime=runtime)
    except Exception:
        logging.exception("[paths_linux] could not install the bundled runtime")
