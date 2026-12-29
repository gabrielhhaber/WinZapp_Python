"""The Neonize engine in the Linux bundle: frozen bridge in neonize_bridge/.

Mirrors macos/bridge_bundle.py using winzapp_tools/bridge_build.py and
neonize-linux-<arch>.so compiled from source (needs Go).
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
NEONIZE_ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}
LOG_TAIL = 8000


def library_name(arch: str) -> str:
    return f"neonize-linux-{NEONIZE_ARCH[arch]}.so"


def bundled_dir(app_dir: str) -> str:
    return os.path.join(app_dir, FOLDER)


def problems(bridge: str, arch: str) -> list:
    found = []
    exe = os.path.join(bridge, EXECUTABLE)
    if not os.path.isfile(exe):
        found.append(f"{EXECUTABLE} is missing")
    elif not os.access(exe, os.X_OK):
        found.append(f"{EXECUTABLE} is not executable")
    so = os.path.join(bridge, "_internal", "neonize", library_name(arch))
    if not os.path.isfile(so):
        found.append(f"_internal/neonize/{library_name(arch)} is missing")
    return found


def require_go(which=shutil.which):
    if which("go") is None:
        sys.exit("Go is needed to build the Neonize bridge's neonize "
                 "(or pass --no-bridge for a build without the Neonize engine)")


def _freezer(freezer):
    if freezer is None:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if root not in sys.path:
            sys.path.insert(0, root)
        from winzapp_tools import bridge_build as freezer
    return freezer


def freeze(root: str, build_dir: str, *, log=print, python=sys.executable, freezer=None) -> str:
    try:
        return str(_freezer(freezer).build(root, os.path.join(build_dir, "bridge"),
                                           base_python=python, log=log))
    except Exception as error:
        sys.exit(f"the Neonize bridge could not be frozen: {error}")


def install(app_dir: str, frozen: str, arch: str, *, log=print, freezer=None) -> str:
    count = _freezer(freezer).stage(frozen, app_dir)
    found = problems(bundled_dir(app_dir), arch)
    if found:
        sys.exit("the bundled Neonize bridge cannot start: " + "; ".join(found))
    log(f"   {count} files in {FOLDER}/")
    return bundled_dir(app_dir)


def bundle(root: str, app_dir: str, build_dir: str, arch: str, *, log=print,
           which=shutil.which, python=sys.executable, freezer=None):
    require_go(which)
    frozen = freeze(root, build_dir, log=log, python=python, freezer=freezer)
    return install(app_dir, frozen, arch, log=log, freezer=freezer)


class Freezing(NamedTuple):
    process: object
    log_path: str
    frozen: str


def start(build_dir: str, *, python=sys.executable, popen=subprocess.Popen,
          at_exit=atexit.register) -> Freezing:
    os.makedirs(build_dir, exist_ok=True)
    log_path = os.path.join(build_dir, "bridge.log")
    env = dict(os.environ, PYINSTALLER_CONFIG_DIR=os.path.join(build_dir, "bridge-pyinstaller"))
    with open(log_path, "wb") as out:
        process = popen([python, os.path.abspath(__file__), "freeze", build_dir],
                        stdout=out, stderr=subprocess.STDOUT, env=env, start_new_session=True)
    at_exit(stop, process)
    return Freezing(process, log_path, os.path.join(build_dir, "bridge", "dist", FOLDER))


def stop(process, *, killpg=getattr(os, "killpg", None)) -> None:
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


def finish(freezing: Freezing, app_dir: str, arch: str, *, log=print, freezer=None) -> str:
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
    return install(app_dir, freezing.frozen, arch, log=log, freezer=freezer)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2 or argv[0] != "freeze":
        sys.exit("usage: bridge_bundle.py freeze <build_dir>")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    print(freeze(root, argv[1], log=lambda *a: print(*a, flush=True)), flush=True)


if __name__ == "__main__":
    main()
