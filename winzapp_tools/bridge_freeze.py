"""Freezing the Neonize bridge into a Mac or Linux bundle.

The bridge is the same program the Windows build ships as neonize_bridge.exe
(bridge_build.py freezes it with PyInstaller from neonize_bridge/.venv, which
neonize_bridge/prepare.py makes and fills with WinZapp's build of neonize,
compiled from source here, so the build needs Go). macos/bridge_bundle.py and
linux/bridge_bundle.py describe their bundle with a BridgeBundle and are run
as scripts for the background freeze.
"""

import atexit
import os
import shutil
import signal
import subprocess
import sys
from typing import NamedTuple

FOLDER = "neonize_bridge"
EXECUTABLE = "neonize_bridge"
#: how much of a failed freeze's output the build shows
LOG_TAIL = 8000


class Freezing(NamedTuple):
    """A freeze running beside the app's own build (build_app.py)."""
    process: object
    log_path: str
    frozen: str


def stop(process, *, killpg=getattr(os, "killpg", None)) -> None:
    """Ends a freeze still running (the build stopped before it needed it),
    with every process it started."""
    if process.poll() is not None:
        return
    for sig, wait in ((signal.SIGTERM, 10), (getattr(signal, "SIGKILL", signal.SIGTERM), None)):
        try:
            if killpg is not None:
                killpg(process.pid, sig)
            else:
                process.terminate()
        except OSError:
            return
        try:
            process.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def _freezer(freezer):
    if freezer is None:
        from winzapp_tools import bridge_build as freezer
    return freezer


class BridgeBundle:
    """One system's bundle.

    *library_name(arch)* is the file neonize loads there, *bundled_dir(app)*
    where the bridge goes, *go_hint* how to install Go, and *script* the
    platform module that ``start`` runs as the freezing child."""

    def __init__(self, *, library_name, bundled_dir, go_hint, script):
        self.library_name = library_name
        self.bundled_dir = bundled_dir
        self.go_hint = go_hint
        self.script = script

    def problems(self, bridge: str, arch: str) -> list:
        """What a bundled bridge lacks to start (empty: nothing). An app with
        a dead bridge would offer the Neonize engine and fail at its first
        start."""
        found = []
        exe = os.path.join(bridge, EXECUTABLE)
        if not os.path.isfile(exe):
            found.append(f"{EXECUTABLE} is missing")
        elif not os.access(exe, os.X_OK):
            found.append(f"{EXECUTABLE} is not executable")
        library = self.library_name(arch)
        if not os.path.isfile(os.path.join(bridge, "_internal", "neonize", library)):
            found.append(f"_internal/neonize/{library} is missing")
        return found

    def require_go(self, which=shutil.which):
        """Stops the build before minutes of work when Go is missing."""
        if which("go") is None:
            sys.exit(f"Go is needed to build the Neonize bridge's neonize: {self.go_hint} "
                     "(or pass --no-bridge for a build without the Neonize engine)")

    def freeze(self, root: str, build_dir: str, *, log=print, python=sys.executable,
               freezer=None) -> str:
        """Freezes the bridge under ``<build_dir>/bridge``; returns the frozen folder."""
        try:
            return str(_freezer(freezer).build(root, os.path.join(build_dir, "bridge"),
                                               base_python=python, log=log))
        except Exception as error:
            sys.exit(f"the Neonize bridge could not be frozen: {error}")

    def install(self, app: str, frozen: str, arch: str, *, log=print, freezer=None) -> str:
        """Stages a frozen bridge into the app and checks it can start. Exits
        the build on any failure: the app must not ship a dead engine."""
        bridge = self.bundled_dir(app)
        count = _freezer(freezer).stage(frozen, os.path.dirname(bridge))
        found = self.problems(bridge, arch)
        if found:
            sys.exit("the bundled Neonize bridge cannot start: " + "; ".join(found))
        log(f"   {count} files in {os.path.relpath(bridge, app)}")
        return bridge

    def bundle(self, root: str, app: str, build_dir: str, arch: str, *, log=print,
               which=shutil.which, python=sys.executable, freezer=None):
        """Freeze the bridge and stage it into the app, one after the other."""
        self.require_go(which)
        frozen = self.freeze(root, build_dir, log=log, python=python, freezer=freezer)
        return self.install(app, frozen, arch, log=log, freezer=freezer)

    def start(self, build_dir: str, *, python=sys.executable, popen=subprocess.Popen,
              at_exit=atexit.register) -> Freezing:
        """Starts freezing the bridge in a child process and returns at once.

        The freeze (prepare.py's Go build of neonize, then PyInstaller) shares
        nothing with the app's steps but the machine, so build_app.py runs it
        while it fetches Node, builds WPPConnect and freezes the app. Its
        output goes to ``<build_dir>/bridge.log``, shown when it fails.

        The child gets its own PyInstaller cache (PYINSTALLER_CONFIG_DIR): on
        macOS PyInstaller rewrites and signs every collected binary in a cache
        shared per Python, with no lock, and the app's freeze collects the
        same libraries at the same time. It sits beside ``bridge/``, which
        bridge_build.build deletes on every run."""
        os.makedirs(build_dir, exist_ok=True)
        log_path = os.path.join(build_dir, "bridge.log")
        env = dict(os.environ,
                   PYINSTALLER_CONFIG_DIR=os.path.join(build_dir, "bridge-pyinstaller"))
        with open(log_path, "wb") as out:
            # its own session: stop() ends the Go build and PyInstaller with it
            process = popen([python, os.path.abspath(self.script), "freeze", build_dir],
                            stdout=out, stderr=subprocess.STDOUT, env=env,
                            start_new_session=True)
        # a build that stops early does not leave the freeze running
        at_exit(stop, process)
        return Freezing(process, log_path, os.path.join(build_dir, "bridge", "dist", FOLDER))

    def finish(self, freezing: Freezing, app: str, arch: str, *, log=print,
               freezer=None) -> str:
        """Waits for ``start``'s freeze and stages its bridge into the app."""
        code = freezing.process.wait()
        if code != 0:
            try:
                with open(freezing.log_path, encoding="utf-8", errors="replace") as handle:
                    tail = handle.read()[-LOG_TAIL:]
            except OSError:
                tail = ""
            log(tail)
            sys.exit(f"the Neonize bridge could not be frozen (exit {code}; "
                     f"full output in {freezing.log_path})")
        return self.install(app, freezing.frozen, arch, log=log, freezer=freezer)

    def main(self, argv=None):
        """``bridge_bundle.py freeze <build_dir>``: the child ``start`` runs."""
        argv = sys.argv[1:] if argv is None else argv
        if len(argv) != 2 or argv[0] != "freeze":
            sys.exit("usage: bridge_bundle.py freeze <build_dir>")
        root = os.path.dirname(os.path.dirname(os.path.abspath(self.script)))
        print(self.freeze(root, argv[1], log=lambda *a: print(*a, flush=True)), flush=True)
