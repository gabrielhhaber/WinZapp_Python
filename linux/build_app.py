#!/usr/bin/env python3
"""Build a self-contained WinZapp bundle for Linux (x86_64).

    python3 linux/build_app.py [--no-deps] [--no-api] [--no-bridge] [--tarball]

Mirrors macos/build_app.py:
  1. Python deps into .pydeps/ (requirements.txt minus Windows-only pins + psutil),
     with uv when it is installed, else pip.
  2. Pinned Node.js (from client/node_download_config.py), SHA-256 checked
     against nodejs.org SHASUMS256.txt.
  3. setup_api.py with that Node -> client/api (the WPPConnect server), in a child
     process beside steps 1 and 4; its output is in linux/build/api.log, and in the
     build's own once it ends.
  4. PyInstaller -> linux/dist/WinZapp/ (runtime hook installs winzapp_linux).
  4b. Optional Neonize bridge -> linux/dist/WinZapp/neonize_bridge/ (needs Go;
      --no-bridge skips it).
  5. Pruned server runtime -> linux/dist/WinZapp/runtime/{api,node,STAMP}
     (runtime_prune.py); copied into $XDG_DATA_HOME/WinZapp/runtime at launch.
  6. --tarball -> linux/dist/WinZapp-linux-<arch>.tar.gz
"""

import argparse
import hashlib
import importlib.util
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import bridge_bundle  # noqa: E402
import runtime_prune  # noqa: E402
from winzapp_tools import app_packages, build_env  # noqa: E402  (bridge_bundle put the root on sys.path)
from winzapp_tools.background_command import BackgroundCommand  # noqa: E402

ROOT = os.path.dirname(HERE)
CLIENT = os.path.join(ROOT, "client")
PYDEPS = os.path.join(ROOT, ".pydeps")
BUILD = os.path.join(HERE, "build")
DIST = os.path.join(HERE, "dist")
APP_DIR = os.path.join(DIST, "WinZapp")
CACHE = os.path.join(HERE, "cache")

ARCH = platform.machine()
NODE_ARCH = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(ARCH)
WINDOWS_ONLY = re.compile(r"^(pywin32|pywin32-ctypes|comtypes|Windows-Toasts|winrt-|pefile)", re.I)
# PyGObject gives the D-Bus notifications and portals; 3.50 builds against
# libgirepository1.0-dev.
LINUX_EXTRA = ["psutil==7.2.2", "PyGObject==3.50.0"]
API_SKIP = {
    "log", "uploads", "WhatsAppImages", "wppconnect_tokens", "tokens", "userDataDir",
    "src", "docs", ".git", ".github", ".husky", ".vscode",
}


def step(msg):
    print(f"\n==> {msg}", flush=True)


def run(cmd, env=None, cwd=None):
    print("  +", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, env=env, cwd=cwd, check=True)


def env_with_pydeps():
    env = dict(os.environ)
    pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = PYDEPS + (os.pathsep + pp if pp else "")
    return env


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url, dest, expected_sha256=None):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    urllib.request.urlretrieve(url, tmp)
    got = sha256_file(tmp)
    if expected_sha256 and got != expected_sha256:
        os.unlink(tmp)
        raise RuntimeError(f"SHA-256 mismatch for {url}: got {got}, expected {expected_sha256}")
    os.replace(tmp, dest)
    return dest


def load_node_config():
    spec = importlib.util.spec_from_file_location(
        "node_download_config", os.path.join(CLIENT, "node_download_config.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def install_deps():
    step("Installing Python dependencies into .pydeps/")
    req_src = os.path.join(ROOT, "requirements.txt")
    req_filtered = os.path.join(BUILD, "requirements-linux.txt")
    os.makedirs(BUILD, exist_ok=True)
    lines = []
    with open(req_src, encoding="utf-8") as fh:
        for raw in fh:
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            pkg = re.split(r"[=<>!;\s]", stripped, 1)[0]
            if WINDOWS_ONLY.match(pkg):
                continue
            lines.append(stripped)
    lines.extend(LINUX_EXTRA)
    with open(req_filtered, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.makedirs(PYDEPS, exist_ok=True)
    run([*app_packages.installer(), "--upgrade", "--target", PYDEPS, "-r", req_filtered])


def fetch_node():
    if not NODE_ARCH:
        sys.exit(f"Unsupported Linux architecture: {ARCH}")
    cfg = load_node_config()
    ver = cfg.NODE_VERSION
    filename = f"node-v{ver}-linux-{NODE_ARCH}.tar.xz"
    top_dir = f"node-v{ver}-linux-{NODE_ARCH}"
    extracted = os.path.join(CACHE, top_dir)
    if os.path.isfile(os.path.join(extracted, "bin", "node")):
        return extracted
    step(f"Downloading Node.js v{ver} ({NODE_ARCH})")
    sums_text = urllib.request.urlopen(cfg.NODE_SHASUMS_URL, timeout=60).read().decode("utf-8")
    expected = None
    for line in sums_text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == filename:
            expected = parts[0]
            break
    if not expected:
        sys.exit(f"Could not find {filename} in {cfg.NODE_SHASUMS_URL}")
    archive = os.path.join(CACHE, filename)
    download(f"https://nodejs.org/dist/v{ver}/{filename}", archive, expected)
    with tarfile.open(archive, "r:xz") as tf:
        tf.extractall(CACHE, filter="data")
    return extracted


def start_api(node_dir):
    """Starts building client/api and returns at once: nothing before bundle_runtime
    reads what it makes. npm fetches no Chrome: the app downloads its own on the
    user's computer."""
    step("WPPConnect server: building in the background (linux/build/api.log)")
    env = env_with_pydeps()
    env["PATH"] = os.path.join(node_dir, "bin") + os.pathsep + env.get("PATH", "")
    env["PUPPETEER_SKIP_DOWNLOAD"] = "1"
    return BackgroundCommand([sys.executable, "-u", os.path.join(ROOT, "setup_api.py")],
                             os.path.join(BUILD, "api.log"), env=env, cwd=ROOT)


def bass_libraries(pydeps):
    """(source, folder in the bundle) for every BASS .so sound_lib ships."""
    folder = os.path.join(pydeps, "sound_lib", "lib", "x64")
    names = sorted(f for f in os.listdir(folder) if f.endswith(".so")) if os.path.isdir(folder) else []
    if "libbass.so" not in names:
        raise RuntimeError(f"libbass.so not found in {folder}")
    return [(os.path.join(folder, f), "sound_lib/lib/x64") for f in names]


def pyinstaller():
    language_resources = os.path.join(BUILD, "languages")
    run([sys.executable, "-m", "winzapp_tools.translations", "compile",
         "--mo-dir", language_resources], cwd=ROOT, env=env_with_pydeps())
    step("PyInstaller -> linux/dist/WinZapp/")
    submodules_only = ["sound_lib", "accessible_output2"]
    collect = [
        "platform_utils", "libloader", "wx",
        "cryptography", "requests", "socketio", "engineio", "pyperclip", "packaging",
        "pyaudio", "aiosqlite", "sounddevice", "livekit",
    ]
    cmd = [
        sys.executable, "-s", "-S", "-m", "PyInstaller",
        "--noconfirm", "--windowed", "--onedir",
        "--name", "WinZapp",
        "--distpath", DIST,
        "--workpath", os.path.join(BUILD, "pyinstaller"),
        "--specpath", BUILD,
        "--paths", CLIENT,
        "--paths", HERE,
        "--runtime-hook", os.path.join(HERE, "rthook_winzapp_linux.py"),
        "--additional-hooks-dir", os.path.join(HERE, "pyi_hooks"),
    ]
    for pkg in collect:
        cmd += ["--collect-all", pkg]
    for pkg in submodules_only:
        cmd += ["--collect-submodules", pkg]
    for mod in (
        "accounts", "coord_locks", "node_coord", "ipc", "update_coord", "app_settings",
        "account_migration", "account_bootstrap", "account_launcher", "account_ui",
        "session_store", "window_title", "winzapp_linux", "psutil",
        "gi", "gi.repository.Gio", "gi.repository.GLib",
    ):
        cmd += ["--hidden-import", mod]
    for f in sorted(os.listdir(os.path.join(HERE, "winzapp_linux"))):
        if f.endswith(".py") and f != "__init__.py":
            cmd += ["--hidden-import", "winzapp_linux." + f[:-3]]
    datas = [
        ("sounds", "sounds"),
        ("api_patches", "api_patches"),
        (os.path.join("data", "settings_default.json"), "data"),
        ("wpp_minimum_version.txt", "."),
    ]
    datas += [(f, ".") for f in os.listdir(CLIENT) if f.startswith("changelog_")]
    for src, dst in datas:
        cmd += ["--add-data", f"{os.path.join(CLIENT, src)}:{dst}"]
    cmd += ["--add-data", f"{language_resources}:languages"]
    # The sound_lib hook collects no binaries: BASS and its plugins go where
    # sound_lib loads them from. It ships x86_64 builds only.
    for src, dst in bass_libraries(PYDEPS):
        cmd += ["--add-binary", f"{src}:{dst}"]
    linux_lib = os.path.join(HERE, "lib")
    if os.path.isdir(linux_lib):
        for f in sorted(os.listdir(linux_lib)):
            full = os.path.join(linux_lib, f)
            if os.path.isfile(full):
                cmd += ["--add-binary", f"{full}:lib"]
    cmd.append(os.path.join(CLIENT, "main.py"))
    if os.path.isdir(APP_DIR):
        shutil.rmtree(APP_DIR)
    run(cmd, env=env_with_pydeps(), cwd=CLIENT)


def bundle_runtime(node_dir):
    step("Server runtime -> linux/dist/WinZapp/runtime/")
    rt = os.path.join(APP_DIR, "runtime")
    if os.path.exists(rt):
        shutil.rmtree(rt)
    os.makedirs(os.path.join(rt, "node"))
    shutil.copy2(os.path.join(node_dir, "bin", "node"), os.path.join(rt, "node", "node"))
    shutil.copytree(os.path.join(node_dir, "lib", "node_modules"),
                    os.path.join(rt, "node", "node_modules"), symlinks=True)
    api_src = os.path.join(CLIENT, "api")
    os.makedirs(os.path.join(rt, "api"))
    for name in os.listdir(api_src):
        if name in API_SKIP:
            continue
        src, dst = os.path.join(api_src, name), os.path.join(rt, "api", name)
        if os.path.isdir(src) and not os.path.islink(src):
            shutil.copytree(src, dst, symlinks=True)
        else:
            shutil.copy2(src, dst, follow_symlinks=False)
    removed, missing = runtime_prune.prune_dev_modules(
        os.path.join(rt, "api"), os.path.join(node_dir, "bin", "node"), NODE_ARCH)
    if missing:
        sys.exit(f"runtime_prune broke server imports: {missing}")
    wa_dir = os.path.join(rt, "api", "node_modules", "@wppconnect", "wa-version")
    if os.path.isdir(wa_dir):
        runtime_prune.trim_wa_catalogue(os.path.join(rt, "api"))
    stamp = time.strftime("%Y%m%d%H%M%S", time.gmtime())
    with open(os.path.join(rt, "STAMP"), "w", encoding="utf-8") as fh:
        fh.write(stamp + "\n")
    print(f"   pruned {removed} dev package(s); STAMP={stamp}")


def make_tarball():
    step(f"Creating WinZapp-linux-{ARCH}.tar.gz")
    out = os.path.join(DIST, f"WinZapp-linux-{ARCH}.tar.gz")
    # pigz compresses on every CPU into the same format. One thread at Python's
    # default level (9) took two minutes on a runner, half of the whole build.
    pigz = shutil.which("pigz")
    if pigz:
        with open(out, "wb") as fh:
            process = subprocess.Popen([pigz, "-6", "-c"], stdin=subprocess.PIPE, stdout=fh)
            with process.stdin, tarfile.open(fileobj=process.stdin, mode="w|") as tf:
                tf.add(APP_DIR, arcname="WinZapp")
            if process.wait() != 0:
                sys.exit(f"pigz failed (exit {process.returncode})")
    else:
        with tarfile.open(out, "w:gz", compresslevel=6) as tf:
            tf.add(APP_DIR, arcname="WinZapp")
    print(f"   wrote {out}")
    return out


def main():
    parser = argparse.ArgumentParser(description="Build WinZapp for Linux")
    parser.add_argument("--no-deps", action="store_true")
    parser.add_argument("--no-api", action="store_true")
    parser.add_argument("--no-bridge", action="store_true")
    parser.add_argument("--tarball", action="store_true")
    args = parser.parse_args()

    if not sys.platform.startswith("linux"):
        sys.exit("linux/build_app.py must be run on Linux")
    if NODE_ARCH != "x64":
        sys.exit(f"Only x86_64 is supported (sound_lib has no BASS for {ARCH})")

    bridge_job = None
    if not args.no_bridge:
        bridge_bundle.require_go()
        bridge_job = bridge_bundle.start(BUILD)

    node_dir = fetch_node()

    def server():
        return None if args.no_api else start_api(node_dir)
    building = server() if build_env.builds_the_pinned_server() else None
    if not args.no_deps:
        install_deps()
    building = building or server()
    pyinstaller()
    if building is not None:
        step("WPPConnect server (setup_api.py)")
        building.finish("setup_api.py")
    bundle_runtime(node_dir)
    if bridge_job is not None:
        bridge_bundle.finish(bridge_job, APP_DIR, ARCH)
    if args.tarball:
        make_tarball()
    step(f"Done: {APP_DIR}")


if __name__ == "__main__":
    main()
