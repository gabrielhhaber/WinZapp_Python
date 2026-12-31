r"""
WinZapp build script — PyInstaller variant.

Build modes:
  --onedir (default):  PyInstaller --onedir -> WinZapp.exe + _internal/
                       Then assemble staging dir + create installer + portable zip.

  --onefile:           PyInstaller --onefile -> WinZapp.exe (single file)
                       All Python deps + external resources (node/, api/, lib/,
                       sounds/, languages/, data/) are embedded in the exe
                       and extracted to a temp directory at runtime.

Steps (onedir default):
  1. Check required tools (pyinstaller, gcc, windres) and pre-built api/ + client/node/
  2. Compile client with PyInstaller -> build/pyinstaller_out/
  3. Assemble staging dir -> WinZapp.exe + _internal/ + lib/ + sounds/ + languages/
                            + data/ + node/ + api/
  4. Compile uninstaller -> build/uninstall.exe, and the updater's guardian
     -> staging/winzapp_update_guard.exe (installer/update_guard.c)
  5. Create payload ZIP (ZIP_DEFLATED) from staging/
  6. Compile installer stub -> build/installer_stub.exe
                            (links zlib statically to inflate the payload)
  7. Append payload ZIP to stub -> dist/WinZappInstaller.exe
  8. Create portable dist/WinZapp.zip

Steps (onefile):
  1. Check tools (no gcc/windres needed)
  2. Compile client with PyInstaller --onefile -> dist/WinZapp.exe
  3. Create portable dist/WinZapp.zip from the single .exe

Before running this script, install its Python dependencies, either way:
  uv sync
  -- or --
  python -m venv venv
  venv\Scripts\pip install -r requirements.txt -r requirements-dev.txt

The script downloads the checksum-verified portable Node.js runtime (replacing
a client/node/ that is not exactly the homologated version) and runs
setup_api.py automatically when client/api/dist/server.js is absent.

Usage:
  uv run build-installer                  (onedir, default)
  uv run build-onefile                    (single-file exe)
  venv\Scripts\python.exe build.py        (onedir, default)
  venv\Scripts\python.exe build.py --onefile

Whichever interpreter starts it, the build runs under the one
winzapp_tools.build_env.select_build_python() picks: WINZAPP_VENV, then the
running virtual environment, then venv\ or .venv\ in the repository.
"""

import os
import re
import sys
import shutil
import subprocess
import zipfile
import argparse
import io
import glob
import tarfile
import urllib.request
import importlib.util
import sysconfig
import hashlib
import uuid
import tempfile
from concurrent.futures import ThreadPoolExecutor

# -- Paths -------------------------------------------------------------------

ROOT_DIR      = os.path.dirname(os.path.abspath(__file__))
CLIENT_DIR    = os.path.join(ROOT_DIR, "client")
INSTALLER_DIR = os.path.join(ROOT_DIR, "installer")
BUILD_DIR     = os.path.join(ROOT_DIR, "build")
DIST_DIR      = os.path.join(ROOT_DIR, "dist")
# External pre-built assets
NODE_DIR      = os.path.join(CLIENT_DIR, "node")
API_DIR       = os.path.join(CLIENT_DIR, "api")

if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)
from winzapp_tools.build_env import (  # noqa: E402
    hand_over_to_build_python,
    portable_node_needs_replacing,
    portable_node_version,
)

# Before uv, build.py hardcoded venv\ and worked from any interpreter. Now it
# builds with the one running it, so a bare `python build.py` is handed to
# venv\ (or .venv\) here — before anything below reads site-packages.
if __name__ == "__main__":
    hand_over_to_build_python(__file__, ROOT_DIR)


def _load_node_download_config():
    """client/node_download_config.py, loaded by path.

    Putting client/ on sys.path instead would let its modules (config,
    version, updater...) shadow anything this script imports afterwards.
    """
    import importlib.util as _ilu
    spec = _ilu.spec_from_file_location(
        "_winzapp_node_download_config",
        os.path.join(CLIENT_DIR, "node_download_config.py"),
    )
    module = _ilu.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Keep the build on the exact portable runtime the application downloads for
# end users. build-windows.yml reads the same file.
_node_config  = _load_node_download_config()
NODE_VERSION     = _node_config.NODE_VERSION
NODE_FILENAME    = _node_config.NODE_FILENAME
NODE_SHASUMS_URL = _node_config.NODE_SHASUMS_URL
NODE_TOP_DIR     = _node_config.NODE_TOP_DIR
NODE_URL         = _node_config.NODE_URL

# The interpreter running this script is the build environment (see
# _hand_over_to_build_python). Invoking PyInstaller as a module keeps it and
# its installed packages in lockstep, under uv and venv alike.
PYTHON_CMD      = sys.executable
PYINSTALLER_CMD = [PYTHON_CMD, "-m", "PyInstaller"]
GCC_CMD         = "gcc"
WINDRES_CMD     = "windres"

# DEFLATE level of the installer payload. Measured on a 1.3 GB tree of
# _internal + node + api: level 6 -> 417.3 MB in 45 s, level 9 -> 414.6 MB in
# 79 s (0.65% smaller for 75% more CI time), so 6 — the same level the
# portable zip uses.
PAYLOAD_COMPRESSLEVEL = 6

# PyInstaller output directories
PYINST_OUTDIR   = os.path.join(BUILD_DIR, "pyinstaller_out")
PYINST_APP_DIR  = os.path.join(PYINST_OUTDIR, "WinZapp")
PYINST_EXE      = os.path.join(PYINST_APP_DIR, "WinZapp.exe")
PYINST_INTERNAL = os.path.join(PYINST_APP_DIR, "_internal")

# Onefile output
ONEFILE_EXE     = os.path.join(DIST_DIR, "WinZapp.exe")

# Staging dir (onedir only)
STAGING_DIR     = os.path.join(BUILD_DIR, "staging_pyinstaller")

# The frozen Neonize bridge (onedir only): built in its own folder, copied to staging
BRIDGE_OUTDIR   = os.path.join(BUILD_DIR, "bridge_out")

# Installer paths (onedir only)
PAYLOAD_ZIP     = os.path.join(BUILD_DIR, "payload_pyinstaller.zip")
INSTALLER_STUB  = os.path.join(BUILD_DIR, "installer_stub.exe")
INSTALLER_RES   = os.path.join(BUILD_DIR, "installer_res.o")
UNINSTALLER_RES = os.path.join(BUILD_DIR, "uninstaller_res.o")
UNINSTALLER_EXE = os.path.join(BUILD_DIR, "uninstall.exe")
UPDATE_GUARD_RES = os.path.join(BUILD_DIR, "update_guard_res.o")
# The updater's guardian (client/core/update_guard_process.py). Shipped at the
# install root in both the installer payload and the portable zip.
UPDATE_GUARD_EXE_NAME = "winzapp_update_guard.exe"
INSTALLER_OUT   = os.path.join(DIST_DIR,  "WinZappInstaller.exe")
PORTABLE_ZIP    = os.path.join(DIST_DIR,  "WinZapp.zip")

SETTINGS_DEFAULT = os.path.join(CLIENT_DIR, "data", "settings_default.json")
HELP_GUIDE_DIR = os.path.join(CLIENT_DIR, "data", "help_guide")

SITE_PACKAGES = sysconfig.get_paths()["purelib"]
SOUND_LIB_X64 = os.path.join(SITE_PACKAGES, "sound_lib", "lib", "x64")
AO2_LIB       = os.path.join(SITE_PACKAGES, "accessible_output2", "lib")

# libopus-0.dll — required by client/core/ogg_opus.py for OGG Opus encoding.
# libopus is a native C library (NOT a Python package).  On Windows it ships
# with MSYS2 (mingw-w64-ucrt-x86_64-opus) or can be installed via Chocolatey /
# vcpkg.  build.py searches common locations; if not found it auto-downloads the
# DLL from the MSYS2 package mirror and saves it to client/lib/.

def _find_opus_dll_on_disk():
    """Search known filesystem locations for libopus-0.dll / opus.dll."""
    candidates = [
        os.path.join(CLIENT_DIR, "lib", "libopus-0.dll"),
        os.path.join(CLIENT_DIR, "lib", "opus.dll"),
        r"C:\msys64\ucrt64\bin\libopus-0.dll",         # MSYS2 UCRT64 (CI + local)
        r"C:\msys64\mingw64\bin\libopus-0.dll",         # MSYS2 MinGW64
        r"C:\msys2\ucrt64\bin\libopus-0.dll",           # alternate MSYS2 root
        r"C:\msys2\mingw64\bin\libopus-0.dll",
        r"C:\ProgramData\chocolatey\bin\libopus-0.dll", # Chocolatey
        r"C:\ProgramData\scoop\shims\libopus-0.dll",    # Scoop
    ]
    for path_dir in os.environ.get("PATH", "").split(os.pathsep):
        if path_dir:
            candidates.append(os.path.join(path_dir, "libopus-0.dll"))
            candidates.append(os.path.join(path_dir, "opus.dll"))
    return next((p for p in candidates if os.path.isfile(p)), None)


def _download_opus_dll():
    """Download libopus-0.dll from the MSYS2 package mirror.

    Uses the MSYS2 packages API to find the latest package URL, then downloads
    and extracts the DLL from the .tar.zst archive into client/lib/.
    Requires the ``zstandard`` package (pyproject.toml / requirements.txt).
    """
    dst_dir = os.path.join(CLIENT_DIR, "lib")
    dst     = os.path.join(dst_dir, "libopus-0.dll")

    print("  [opus] libopus-0.dll not found locally — downloading from MSYS2...")

    try:
        import zstandard  # pyproject.toml / requirements.txt
    except ImportError:
        print("  [WARN] 'zstandard' package not installed; cannot auto-download libopus.")
        print("         Run: uv sync  (or: pip install -r requirements.txt)")
        return None

    # Query the MSYS2 package API to discover the download URL for the latest
    # opus package in the UCRT64 repository.
    api_url = (
        "https://packages.msys2.org/api/packages/ucrt64/"
        "mingw-w64-ucrt-x86_64-opus"
    )
    try:
        req = urllib.request.Request(api_url, headers={"User-Agent": "WinZapp-build"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            import json
            info = json.loads(resp.read())
        # The API returns a list; pick the first (most recent).
        entry = info[0] if isinstance(info, list) else info
        pkg_filename = entry.get("filename") or entry.get("name") or ""
        pkg_url = (
            entry.get("url")
            or entry.get("download_url")
            or (
                f"https://mirror.msys2.org/mingw/ucrt64/{pkg_filename}"
                if pkg_filename else ""
            )
        )
    except Exception as exc:
        # API query failed — fall back to a pinned version URL.
        print(f"  [opus] MSYS2 API unavailable ({exc}); using pinned version 1.5.2.")
        pkg_url = (
            "https://mirror.msys2.org/mingw/ucrt64/"
            "mingw-w64-ucrt-x86_64-opus-1.5.2-1-any.pkg.tar.zst"
        )

    if not pkg_url:
        print("  [WARN] Could not determine libopus package URL.")
        return None

    print(f"  [opus] Downloading {pkg_url} ...")
    try:
        req = urllib.request.Request(pkg_url, headers={"User-Agent": "WinZapp-build"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            pkg_data = resp.read()
    except Exception as exc:
        print(f"  [WARN] Download failed: {exc}")
        return None

    # The .pkg.tar.zst archive is a zstd-compressed tar.
    # Inside, the DLL lives at  ucrt64/bin/libopus-0.dll
    print("  [opus] Extracting libopus-0.dll ...")
    try:
        dctx = zstandard.ZstdDecompressor()
        with dctx.stream_reader(io.BytesIO(pkg_data)) as zst_reader:
            with tarfile.open(fileobj=zst_reader) as tar:
                dll_member = next(
                    (m for m in tar.getmembers()
                     if m.name.endswith("/libopus-0.dll") or m.name == "libopus-0.dll"),
                    None,
                )
                if dll_member is None:
                    print("  [WARN] libopus-0.dll not found inside the package.")
                    return None
                f = tar.extractfile(dll_member)
                os.makedirs(dst_dir, exist_ok=True)
                with open(dst, "wb") as out:
                    out.write(f.read())
    except Exception as exc:
        print(f"  [WARN] Extraction failed: {exc}")
        return None

    print(f"  [opus] Saved to {dst}")
    return dst


def _find_opus_dll():
    """Find or auto-download libopus-0.dll for bundling."""
    found = _find_opus_dll_on_disk()
    if found:
        return found
    # Not found locally — attempt auto-download.
    downloaded = _download_opus_dll()
    if downloaded:
        return downloaded
    print(
        "  [WARN] libopus-0.dll not found and auto-download failed.\n"
        "         Voice messages will not work in the built app.\n"
        "         To fix: install MSYS2 and run:\n"
        "           pacman -S mingw-w64-ucrt-x86_64-opus\n"
        "         Or copy libopus-0.dll to client/lib/libopus-0.dll"
    )
    return None

OPUS_DLL = _find_opus_dll()


def ffmpeg_exe():
    """Find or download ffmpeg.exe and place it in client/lib/ for bundling. Asked
    for when it is bundled and not before: it comes with the server's packages."""
    lib_dir = os.path.join(CLIENT_DIR, "lib")
    os.makedirs(lib_dir, exist_ok=True)
    dst = os.path.join(lib_dir, "ffmpeg.exe")
    if os.path.isfile(dst):
        return dst

    import glob as _glob
    installer_root = os.path.join(CLIENT_DIR, "api", "node_modules", "@ffmpeg-installer")
    hits = _glob.glob(os.path.join(installer_root, "**", "ffmpeg.exe"), recursive=True)
    if not hits:
        hits = _glob.glob(os.path.join(installer_root, "**", "ffmpeg"), recursive=True)
    ffmpeg_src = hits[0] if hits else shutil.which("ffmpeg")

    if not (ffmpeg_src and os.path.isfile(ffmpeg_src)):
        try:
            print("  [INFO] Downloading portable ffmpeg.exe for release bundle...")
            import zipfile, tempfile, urllib.request
            dl_url = "https://github.com/ffbinaries/ffbinaries-prebuilt/releases/download/v4.4.1/ffmpeg-4.4.1-win-64.zip"
            temp_zip = os.path.join(tempfile.gettempdir(), "ffmpeg_build_win.zip")
            urllib.request.urlretrieve(dl_url, temp_zip)
            with zipfile.ZipFile(temp_zip, "r") as zf:
                zf.extract("ffmpeg.exe", lib_dir)
            if os.path.isfile(dst):
                return dst
        except Exception as dl_err:
            print(f"  [WARN] Failed to download prebuilt ffmpeg: {dl_err}")

    if ffmpeg_src and os.path.isfile(ffmpeg_src):
        shutil.copy2(ffmpeg_src, dst)
        return dst
    return None

# Directories inside api/ that must NOT be copied
API_EXCLUDE_DIRS  = {
    "wppconnect_tokens", "userDataDir", ".git", "__pycache__", "node_modules",
    ".github", ".husky", ".vscode", "src", "log", "tokens", "uploads",
    "WhatsAppImages", "tests", "coverage",
    ".cache",
}
API_EXCLUDE_FILES = {
    ".gitignore", "README-SETUP.md", ".babelrc", ".eslintignore", ".eslintrc.js",
    ".eslintrc.json", ".prettierrc", ".prettierignore", "jest.config.js",
    "tsconfig.json", "tsconfig.tsbuildinfo", "README.md", "CHANGELOG.md",
    "LICENSE", "LICENSE.header", "license-checker-config.json",
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", ".yarnrc.yml",
    ".env.example", "nodemon.json", ".npmignore", ".npmrc",
    ".commitlintrc.json", ".dockerignore", ".release-it.yml",
    "Dockerfile", "docker-compose.yml", "requests.http",
    "swagger-backup.json",
}
API_EXCLUDE_SUB_DIRS = {"tests", "types"}

# WinZapp's own patches on top of upstream wppconnect-server (same list as
# setup_api.py's custom_files). API_EXCLUDE_DIRS skips all of src/ wholesale
# since only the compiled client/api/dist/server.js runs at build time — but
# the user wants these specific source files copied into the shipped api/
# folder too (alongside .env/start.js/package.json/config.json) so they're
# visible/patchable directly from an extracted install, not just at dev time.
API_CUSTOM_SRC_FILES = [
    "src/config.ts",
    "src/util/callMediaBridge.ts",
    "src/util/voipInitPolicy.ts",
    "src/util/groupCallRuntime.ts",
    "src/util/forwardRuntime.ts",
    "src/util/statusReactionRuntime.ts",
    "src/util/quotedMessagePreflight.ts",
    "src/util/messageStampRepair.ts",
    "src/util/contactPresenceRuntime.ts",
    "src/util/contactPresenceBridge.ts",
    "src/util/groupPresenceBridge.ts",
    "src/util/messageStarBridge.ts",
    "src/util/messageStatePageBridge.ts",
    "src/util/messageDeleteBridge.ts",
    "src/util/chatSettingsBridge.ts",
    "src/util/chatTimerBridge.ts",
    "src/util/mediaAddress.ts",
    "src/util/mediaReuploadBridge.ts",
    "src/util/mediaReupload.ts",
    "src/util/stickersRuntime.ts",
    "src/controller/stickersController.ts",
    "src/util/messagePinBridge.ts",
    "src/util/chatDeletedBridge.ts",
    "src/util/groupMetadataBridge.ts",
    "src/util/contactStateBridge.ts",
    "src/util/profilePictureBridge.ts",
    "src/util/blockStateBridge.ts",
    "src/util/privacyEventsBridge.ts",
    "src/util/onlinePresenceDiagnostics.ts",
    "src/util/listChatsDiag.ts",
    "src/util/createSessionUtil.ts",
    "src/util/functions.ts",
    "src/util/logger.ts",
    "src/util/tokenStore/fileTokenStory.ts",
    "src/middleware/statusConnection.ts",
    "src/middleware/auth.ts",
    "src/middleware/socketAuth.ts",
    "src/controller/callController.ts",
    "src/controller/deviceController.ts",
    "src/controller/groupOperationsController.ts",
    "src/tests/controller/groupOperationsController.test.ts",
    "src/controller/messageController.ts",
    "src/controller/sessionController.ts",
    "src/controller/statusController.ts",
    "dist/middleware/auth.js",
]

# -- CLI --------------------------------------------------------------------

parser = argparse.ArgumentParser(
    description="WinZapp build script — PyInstaller variant"
)
parser.add_argument(
    "--onefile", action="store_true",
    help="Build single-file .exe with all resources embedded (default: onedir)"
)
parser.add_argument(
    "--skip-bridge", action="store_true",
    help="Leave the Neonize bridge out of the build (quick local builds; releases include it)"
)
args = parser.parse_args()
ONEFILE = args.onefile

# -- Helpers ----------------------------------------------------------------

def step(msg):
    print(f"\n{'-'*60}")
    print(f"  {msg}")
    print('-'*60)

def run(cmd, cwd=None):
    print(f"  $ {' '.join(str(c) for c in cmd)}")
    result = subprocess.run(cmd, cwd=cwd)
    if result.returncode != 0:
        print(f"\n[ERROR] Command failed with exit code {result.returncode}.")
        sys.exit(result.returncode)

def walk_dir(root, exclude_top_dirs=None, exclude_top_files=None, exclude_sub_dirs=None):
    exclude_top_dirs  = exclude_top_dirs  or set()
    exclude_top_files = exclude_top_files or set()
    exclude_sub_dirs  = exclude_sub_dirs  or set()
    for dirpath, dirs, files in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        top = rel_dir.split(os.sep)[0] if rel_dir != "." else ""
        if top in exclude_top_dirs:
            dirs.clear()
            continue
        dirs[:] = [d for d in dirs if not (
            (rel_dir == "." and d in exclude_top_dirs) or
            d in exclude_sub_dirs
        )]
        for fname in files:
            if rel_dir == "." and fname in exclude_top_files:
                continue
            abs_path = os.path.join(dirpath, fname)
            rel_path = os.path.relpath(abs_path, root).replace("\\", "/")
            yield abs_path, rel_path

def _api_patches_out_of_sync():
    """Return the client/api_patches/ relative paths that differ from (or
    are missing in) client/api/ — the same drift tests/test_api_patches_in_sync.py
    checks for CI. Patched files a dev edited only in client/api_patches/
    (the tracked source of truth) without re-running setup_api.py would
    otherwise silently ship whatever client/api/dist/server.js was already
    built from — a stale/reverted patch baked into the release with no
    warning, since check_tools() below only ever verified dist/server.js
    *exists*, never that it matches the current patches.
    """
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "setup_api", os.path.join(ROOT_DIR, "setup_api.py")
    )
    setup_api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(setup_api)

    out_of_sync = []
    for rel_path in setup_api.CUSTOM_ROOT_FILES + setup_api.CUSTOM_SRC_FILES:
        patch_path = os.path.join(setup_api.API_PATCHES_DIR, rel_path)
        live_path  = os.path.join(setup_api.CLIENT_API_DIR, rel_path)
        if not os.path.isfile(patch_path):
            continue  # nothing tracked to compare against for this one
        if not os.path.isfile(live_path):
            out_of_sync.append(rel_path)
            continue
        with open(patch_path, "rb") as f:
            patch_bytes = f.read()
        with open(live_path, "rb") as f:
            live_bytes = f.read()
        if patch_bytes != live_bytes:
            out_of_sync.append(rel_path)
    return out_of_sync


def _resync_api_patches(out_of_sync):
    """Re-run setup_api.py so it restores the drifted files from
    client/api_patches/ and rebuilds client/api/dist/server.js from them —
    a plain file copy alone would leave dist/server.js stale (it's
    precompiled JS; only `npm run build` regenerates it from the patched
    .ts sources), exactly the gap that made this drift shippable at all.
    """
    print("  [WARN] client/api/ has drifted from client/api_patches/ — re-running setup_api.py:")
    for rel_path in out_of_sync:
        print(f"           {rel_path}")
    run([PYTHON_CMD, os.path.join(ROOT_DIR, "setup_api.py")])


def _download_portable_node():
    """Download and checksum-verify the runtime bundled into local builds."""
    print(f"  [bootstrap] Downloading portable Node.js v{NODE_VERSION}...")
    # ignore_cleanup_errors: a scanner briefly holding a file in the retired
    # runtime must not fail a build whose Node.js was already replaced.
    with tempfile.TemporaryDirectory(prefix="winzapp-node-", dir=ROOT_DIR,
                                     ignore_cleanup_errors=True) as tmp:
        archive = os.path.join(tmp, NODE_FILENAME)
        checksums = os.path.join(tmp, "SHASUMS256.txt")
        urllib.request.urlretrieve(NODE_URL, archive)
        urllib.request.urlretrieve(NODE_SHASUMS_URL, checksums)

        with open(checksums, encoding="utf-8") as fh:
            expected = next(
                (line.split()[0] for line in fh if line.rstrip().endswith(NODE_FILENAME)),
                None,
            )
        with open(archive, "rb") as fh:
            actual = hashlib.sha256(fh.read()).hexdigest()
        if not expected or actual.lower() != expected.lower():
            raise RuntimeError(
                f"Node.js checksum mismatch for {NODE_FILENAME}: "
                f"expected {expected or 'missing'}, got {actual}"
            )

        with zipfile.ZipFile(archive) as zf:
            zf.extractall(tmp)
        extracted = os.path.join(tmp, NODE_TOP_DIR)
        if not os.path.isfile(os.path.join(extracted, "node.exe")):
            raise RuntimeError("Node.js archive did not contain node.exe")
        retired = None
        if os.path.isdir(NODE_DIR):
            # Rename first: it fails atomically while node.exe is running,
            # where rmtree would delete half the folder and then stop on the
            # locked exe, leaving no working Node.js at all.
            retired = os.path.join(tmp, "node-previous")
            try:
                os.rename(NODE_DIR, retired)
            except OSError as exc:
                raise RuntimeError(
                    f"Could not replace {NODE_DIR} ({exc}). Is a WinZapp or "
                    "node.exe started from it still running?"
                ) from exc
        try:
            shutil.move(extracted, NODE_DIR)
        except OSError:
            # Put the previous runtime back rather than leave none at all.
            if retired and not os.path.exists(NODE_DIR):
                os.rename(retired, NODE_DIR)
            raise
    print(f"  [bootstrap] Portable Node.js ready at {NODE_DIR}")


def side_by_side() -> bool:
    """Whether the steps that share nothing run at the same time: on CI. On a
    maintainer's machine npm, a Go build and two PyInstallers at once leave too
    little for the screen reader."""
    return bool(os.environ.get("CI"))


def server_is_built() -> bool:
    return os.path.isfile(os.path.join(API_DIR, "dist", "server.js"))


def ensure_build_assets():
    """Prepare generated runtime inputs that a local build should not require manually."""
    # Checked before the bootstrap below, which can spend minutes downloading
    # Node.js and running setup_api.py only for check_tools() to then report
    # that the onedir build was never possible on this machine.
    if not ONEFILE:
        missing_native = [t for t in (GCC_CMD, WINDRES_CMD) if shutil.which(t) is None]
        if missing_native:
            print(
                f"\n[ERROR] {', '.join(missing_native)} not found in PATH. The installer "
                "build needs MSYS2 UCRT64 (gcc + binutils); use --onefile to build "
                "without them."
            )
            sys.exit(1)
        check_static_zlib()
    installed = portable_node_version(os.path.join(NODE_DIR, "node.exe"))
    if portable_node_needs_replacing(installed, NODE_VERSION):
        if installed:
            print(
                f"  [bootstrap] client/node/ is Node.js v{installed}; "
                f"the homologated runtime is v{NODE_VERSION}."
            )
        _download_portable_node()
    # The onefile build embeds the server; the onedir one can wait for it (start_server).
    if not server_is_built() and (ONEFILE or not side_by_side()):
        print("  [bootstrap] WPPConnect API is missing; running setup_api.py...")
        run([PYTHON_CMD, os.path.join(ROOT_DIR, "setup_api.py")])


# -- Step 1: Check tools and pre-built assets --------------------------------

def find_static_zlib(gcc=GCC_CMD):
    """Path of libz.a as gcc would link it, or None when it is not installed.

    The installer stub inflates the payload with zlib linked statically
    (-l:libz.a), so the finished installer has no DLL beside it. MSYS2's gcc
    package depends on mingw-w64-ucrt-x86_64-zlib, so it is normally there;
    `gcc -print-file-name` echoes the bare name back when it is not.
    """
    try:
        out = subprocess.run([gcc, "-print-file-name=libz.a"], capture_output=True,
                             text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return out if out and os.path.isfile(out) else None


def check_static_zlib():
    if find_static_zlib() is None:
        print(
            "\n[ERROR] libz.a (static zlib) was not found by gcc. The installer "
            "inflates its compressed payload with it. In MSYS2 UCRT64 run:\n"
            "    pacman -S mingw-w64-ucrt-x86_64-zlib\n"
            "(it normally comes with mingw-w64-ucrt-x86_64-gcc), or use --onefile "
            "to build without the installer."
        )
        sys.exit(1)


def check_tools():
    step("1/8  Checking required tools and pre-built assets")
    missing = []

    if importlib.util.find_spec("PyInstaller") is None:
        missing.append(
            f"pyinstaller  (not installed for {PYTHON_CMD})\n"
            "    Install with: uv sync\n"
            "    or: pip install -r requirements.txt -r requirements-dev.txt"
        )

    if not ONEFILE:
        for tool, name in [(GCC_CMD, "gcc"), (WINDRES_CMD, "windres")]:
            if shutil.which(tool) is None:
                missing.append(f"{name}  (not found in PATH)")

    node_exe = os.path.join(NODE_DIR, "node.exe")
    if not os.path.isfile(node_exe):
        missing.append(
            f"client/node/node.exe  (download portable Node.js for Windows x64 and "
            f"extract to {NODE_DIR})"
        )

    if OPUS_DLL:
        print(f"  [opus] libopus found: {OPUS_DLL}")
    else:
        print(
            "  [WARN] libopus-0.dll not found — voice messages will fail in the built app.\n"
            "         Install MSYS2 and run: pacman -S mingw-w64-ucrt-x86_64-opus\n"
            "         Or copy libopus-0.dll to client/lib/"
        )

    if missing:
        print("\n[ERROR] Missing required tools or pre-built assets:")
        for m in missing:
            print(f"  - {m}")
        sys.exit(1)

    print("  All tools and assets found.")


def start_server():
    """On CI, starts building client/api beside the two freezes, which do not read
    it, and returns it for check_server() to collect. None when it is there already
    (ensure_build_assets() builds it first anywhere else)."""
    if server_is_built() or not side_by_side():
        return None
    from winzapp_tools.background_command import BackgroundCommand

    print("\n  Building the WPPConnect server in the background (build/api.log)", flush=True)
    return BackgroundCommand([PYTHON_CMD, "-u", os.path.join(ROOT_DIR, "setup_api.py")],
                             os.path.join(BUILD_DIR, "api.log"), cwd=ROOT_DIR)


def check_server(building=None):
    """client/api is there and is what client/api_patches/ makes. *building* is
    start_server()'s, already on its way."""
    if building is not None:
        building.finish("Setting up the WPPConnect server")
    # Catch client/api/ having drifted from client/api_patches/ (a patch edited
    # but setup_api.py never re-run) before checking dist/server.js below —
    # re-running setup_api.py here both restores the patches AND rebuilds
    # dist/server.js from them, closing the gap that let a stale/reverted patch
    # ship silently.
    if os.path.isdir(API_DIR):
        out_of_sync = _api_patches_out_of_sync()
        if out_of_sync:
            _resync_api_patches(out_of_sync)
    if not server_is_built():
        print(
            "\n[ERROR] client/api/dist/server.js  -- WPPConnect Server API not built,\n"
            "    even after running setup_api.py. Check its output above, then\n"
            "    retry with:  uv run setup-api  (or: python setup_api.py)"
        )
        sys.exit(1)

# -- Step 2: PyInstaller compile --------------------------------------------


# -- Windows VERSIONINFO resource --------------------------------------------

def _app_version_tuple():
    """(major, minor, patch, build) read off client/version.py.

    Windows VERSIONINFO wants exactly four 16-bit integers, and WinZapp's own
    version string may carry a pre-release suffix ("0.25.0.0beta",
    "1.0.0.2154alpha" — see the auto-updater section of CLAUDE.md), which has
    no place in the resource. Only the numeric components are read; a missing
    or unparseable one becomes 0 rather than failing the build, and each is
    clamped to 65535 because an alpha's fourth component is a commit count and
    will eventually pass that.
    """
    version = ""
    version_py = os.path.join(CLIENT_DIR, "version.py")
    try:
        with io.open(version_py, encoding="utf-8") as fh:
            for line in fh:
                if line.strip().startswith("__version__"):
                    version = line.split("=", 1)[1].strip().strip("\"'")
                    break
    except OSError:
        pass
    parts = []
    for chunk in re.split(r"[.\-+]", version):
        m = re.match(r"^(\d+)", chunk.strip())
        parts.append(min(int(m.group(1)), 65535) if m else 0)
    parts = (parts + [0, 0, 0, 0])[:4]
    return version or "0.0.0.0", tuple(parts)


def _write_version_file(work_dir):
    """Generate the PyInstaller --version-file that fills in Windows'
    Properties > Details for WinZapp.exe (issue #88).

    Without it the built exe carries no VERSIONINFO resource at all: Windows
    shows blank File description / File version / Product name, which also
    makes the process indistinguishable in Task Manager and unhelpful to
    anyone reporting a bug ("which version are you running?"). Generated on
    every build from client/version.py, so it cannot drift from the version
    the app itself displays — that is the "updated automatically as part of
    the build process" half of the request.

    Note this covers WinZapp.exe only. The onedir installer/uninstaller stubs
    are C, compiled through installer/*.rc by windres, and would need their own
    (generated) VERSIONINFO block there.
    """
    display, (maj, minr, patch, build) = _app_version_tuple()
    os.makedirs(work_dir, exist_ok=True)
    path = os.path.join(work_dir, "winzapp_version_info.txt")
    content = f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({maj}, {minr}, {patch}, {build}),
    prodvers=({maj}, {minr}, {patch}, {build}),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [StringStruct('CompanyName', 'WinZapp'),
         StringStruct('FileDescription', 'WinZapp - accessible WhatsApp client'),
         StringStruct('FileVersion', '{display}'),
         StringStruct('InternalName', 'WinZapp'),
         StringStruct('LegalCopyright', '© 2026 WinZapp - GPLv3'),
         StringStruct('OriginalFilename', 'WinZapp.exe'),
         StringStruct('ProductName', 'WinZapp'),
         StringStruct('ProductVersion', '{display}')])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    with io.open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    print(f"  [versioninfo] {display} -> {path}")
    return path


def write_build_stamp():
    """(folder, stamp): a module with this build's stamp, for WinZapp.exe. The
    same stamp goes into _internal (stamp_internal), and WinZapp compares them
    at start (client/core/install_consistency.py). Random per build: two test
    builds share one version."""
    stamp = f"{_app_version_tuple()[0]}+{uuid.uuid4().hex}"
    folder = os.path.join(BUILD_DIR, "build_stamp")
    os.makedirs(folder, exist_ok=True)
    with io.open(os.path.join(folder, "winzapp_build_stamp.py"), "w", encoding="ascii") as fh:
        fh.write(f"STAMP = {stamp!r}\n")
    return folder, stamp


def stamp_internal(internal_dir, stamp):
    # client/core/install_consistency.py: STAMP_FILE, and why it has a folder.
    path = os.path.join(internal_dir, "~winzapp_stamp", "winzapp_build_stamp.txt")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="ascii") as fh:
        fh.write(stamp)


def pyinstaller_compile():
    from pathlib import Path
    from winzapp_tools.translation_build import prepare_runtime

    prepare_runtime(Path(ROOT_DIR), Path(BUILD_DIR) / "languages")
    mode = "onefile" if ONEFILE else "onedir"
    step(f"2/8  Compiling client with PyInstaller (--{mode})")

    os.makedirs(BUILD_DIR, exist_ok=True)

    if ONEFILE:
        os.makedirs(DIST_DIR, exist_ok=True)
    else:
        os.makedirs(PYINST_OUTDIR, exist_ok=True)
        if os.path.isdir(PYINST_APP_DIR):
            shutil.rmtree(PYINST_APP_DIR)

    work_dir = os.path.join(BUILD_DIR, "pyinstaller_work")

    collect_all = [
        "sound_lib",
        "accessible_output2",
        "platform_utils",
        "libloader",
        "wx",
        "cryptography",
        "PIL",
        "requests",
        "socketio",
        "engineio",
        "pyperclip",
        "packaging",
        "windows_toasts",
        "winrt",
        "pyaudio",
        "aiosqlite",
        # Local (offline) transcription of voice messages. faster_whisper
        # reaches ctranslate2, av, tokenizers and huggingface_hub through
        # imports PyInstaller's static analysis does not follow (huggingface_hub
        # additionally resolves its own names through a lazy module __getattr__,
        # which nothing static can follow at all), and the voice-activity
        # filter's silero model is a *data* file in faster_whisper/assets, which
        # --collect-all brings along: it collects each package's data files and
        # binaries as well as its modules, where a bare --hidden-import would
        # ship the code and leave the .onnx behind.
        #
        # It costs around 190 MB in the staged app, measured on the installed
        # packages: av + av.libs ~68 MB, ctranslate2 ~60 MB, onnxruntime
        # ~45 MB, the rest small. That is the size on disk once installed; the
        # installer payload is deflated (PAYLOAD_COMPRESSLEVEL), so the
        # download grows by less than that — how much less was not measured for
        # these packages on their own. It is not avoidable while the
        # transcription is local, since the alternative is sending the user's
        # audio to somebody's server, which is the thing this feature exists
        # not to do. The models themselves are NOT bundled: they are
        # downloaded on demand into the folder core/transcription/model_store
        # owns.
        #
        # What is NOT in here, deliberately: the CUDA runtime. The ctranslate2
        # wheel ships ctranslate2.dll and a cuDNN *stub loader* only, and
        # resolves cublas64_12.dll dynamically at run time — so a release built
        # from this list runs the transcription on the CPU anywhere, and on the
        # GPU only where a CUDA runtime is already present. Bundling it would
        # be some 500 MB for every user; part 4 downloads it, the way the
        # models are downloaded, when the user takes the explicit action to
        # install the CUDA libraries in the transcription settings
        # (`transcription_cuda_install_btn`); turning NVIDIA acceleration on
        # downloads nothing by itself.
        "faster_whisper",
        "ctranslate2",
        "av",
        "tokenizers",
        "huggingface_hub",
        # Offline message translation (core/text_translation, issue #798) runs
        # on the ctranslate2 and tokenizers above; these two are imported only
        # inside local_engine's functions, which static analysis cannot see.
        # sentencepiece tokenises M2M-100, SMaLL-100 and mBART-50 (a ~2 MB
        # extension); py3langid detects the source language and its model is a
        # *data* file of the package, which only --collect-all ships.
        "sentencepiece",
        "py3langid",
        # HTTPS that verifies through the Windows certificate store — see
        # client/core/tls_trust.py. Pure Python, and small.
        "truststore",
        # WebRTC echo cancellation and noise suppression for calls
        # (core/call_audio_processing.py). The module lives in
        # livekit/rtc/resources/livekit_ffi.dll (~25 MB), a data file that
        # livekit loads through importlib.resources, so only --collect-all
        # ships it; without it calls go out with no echo cancellation at all.
        "livekit",
    ]

    cmd = [
        *PYINSTALLER_CMD,
        "--onefile" if ONEFILE else "--onedir",
        "--windowed",
        "--name", "WinZapp",
        "--distpath", DIST_DIR if ONEFILE else PYINST_OUTDIR,
        "--workpath", work_dir,
        "--version-file", _write_version_file(work_dir),
        "--noconfirm",
    ]

    for pkg in collect_all:
        cmd += ["--collect-all", pkg]

    # onnxruntime is reached only from inside faster-whisper's voice-activity
    # filter, so PyInstaller has to be told it exists. --hidden-import would be
    # the tidier spelling — pyinstaller-hooks-contrib already ships
    # hook-onnxruntime.py for the provider DLLs, and --collect-all additionally
    # drags in onnxruntime.transformers and .quantization, whose imports of
    # torch/transformers/psutil are absent here and fill the build log with
    # warnings. It stays --collect-all anyway, and the asymmetry is the point:
    # if onnxruntime fails to import in a frozen build ONLY, the filter falls
    # back (faster_whisper_backend._run) and every transcription comes with a
    # spoken warning that Whisper may have invented sentences in the silence at
    # the end of the note (TranscriptionResult.vad_used) — the text stays usable
    # but untrustworthy on every install. Noise in a build log costs a developer
    # a squint; the other way costs every user that warning. Revisit once a
    # frozen build has actually been exercised with a voice note.
    cmd += ["--collect-all", "onnxruntime"]

    cmd += ["--paths", CLIENT_DIR]
    stamp_dir, stamp = write_build_stamp()
    cmd += ["--paths", stamp_dir, "--hidden-import", "winzapp_build_stamp"]

    # In onefile mode, embed external resources as --add-data / --add-binary
    if ONEFILE:
        add_data_pairs = [
            (NODE_DIR, "node"),
            (API_DIR, "api"),
            (SOUND_LIB_X64, "lib"),
            (AO2_LIB, "lib"),
            (os.path.join(CLIENT_DIR, "sounds"), "sounds"),
            (os.path.join(BUILD_DIR, "languages"), "languages"),
            (SETTINGS_DEFAULT, os.path.join("data", "settings_default.json")),
            (HELP_GUIDE_DIR, os.path.join("data", "help_guide")),
        ]
        wpp_min_version_file = os.path.join(CLIENT_DIR, "wpp_minimum_version.txt")
        if os.path.isfile(wpp_min_version_file):
            add_data_pairs.append((wpp_min_version_file, "wpp_minimum_version.txt"))

        for src, dst in add_data_pairs:
            if os.path.exists(src):
                cmd += ["--add-data", f"{src};{dst}"]

        # libopus DLL must be bundled as a binary so ctypes can load it at runtime
        if OPUS_DLL:
            cmd += ["--add-binary", f"{OPUS_DLL};lib"]
        ffmpeg = ffmpeg_exe()
        if ffmpeg:
            cmd += ["--add-binary", f"{ffmpeg};lib"]

    # Multi-account modules that may be reached only via lazy imports — pin them
    # as hidden imports so PyInstaller always bundles them even if a top-level
    # static import path doesn't reach them (e.g. session_store is imported only
    # from the live session flow). Belt-and-suspenders; harmless if already found.
    for _hm in ("accounts", "coord_locks", "node_coord", "ipc", "update_coord",
                "app_settings", "account_migration", "account_bootstrap",
                "account_launcher", "account_ui", "session_store", "window_title"):
        cmd += ["--hidden-import", _hm]

    cmd.append(os.path.join(CLIENT_DIR, "main.py"))

    run(cmd, cwd=CLIENT_DIR)

    if ONEFILE:
        if not os.path.isfile(ONEFILE_EXE):
            print(f"[ERROR] PyInstaller did not produce {ONEFILE_EXE}")
            sys.exit(1)
        size_mb = os.path.getsize(ONEFILE_EXE) / (1024 * 1024)
        print(f"  -> {ONEFILE_EXE}  ({size_mb:.1f} MB)")
    else:
        if not os.path.isfile(PYINST_EXE):
            print(f"[ERROR] PyInstaller did not produce {PYINST_EXE}")
            sys.exit(1)
        size_mb = os.path.getsize(PYINST_EXE) / (1024 * 1024)
        print(f"  -> {PYINST_EXE}  ({size_mb:.1f} MB)")
        if os.path.isdir(PYINST_INTERNAL):
            stamp_internal(PYINST_INTERNAL, stamp)
            count = sum(1 for _, _, fs in os.walk(PYINST_INTERNAL) for _ in fs)
            print(f"  -> {PYINST_INTERNAL}  ({count} files)")

# -- Step 2b: Freeze the Neonize bridge (onedir only) ------------------------

def stages_node(bridge_staged: bool) -> bool:
    """Whether the onedir build carries the portable Node.js runtime. A build
    with the Neonize bridge does not: Node is only for WPPConnect, which
    downloads it (checksum-verified, ui/dialogs/node_download.py) the first time
    it is chosen. Without a bridge WPPConnect is the only engine, so Node stays
    in the build."""
    return not bridge_staged


def start_neonize_bridge():
    """On CI, starts freezing the bridge beside the client's own PyInstaller and
    returns it for freeze_neonize_bridge() to collect: neither reads what the
    other writes. None anywhere else (side_by_side)."""
    if args.skip_bridge or not side_by_side():
        return None
    from winzapp_tools.background_command import BackgroundCommand

    print("\n  Freezing the Neonize bridge in the background (build/bridge.log)", flush=True)
    # Its own PyInstaller cache folder: the default one is shared, without a lock.
    env = dict(os.environ, PYINSTALLER_CONFIG_DIR=os.path.join(BUILD_DIR, "bridge_pyinstaller"))
    return BackgroundCommand(
        [PYTHON_CMD, "-u", "-m", "winzapp_tools.bridge_build", ROOT_DIR, BRIDGE_OUTDIR],
        os.path.join(BUILD_DIR, "bridge.log"), env=env, cwd=ROOT_DIR)


def freeze_neonize_bridge(freezing=None):
    """The Neonize bridge, frozen with the PyInstaller this build uses, ships
    beside the WPPConnect API (api/); Node.js is not bundled (stages_node()).
    *freezing* is start_neonize_bridge()'s, already on its way."""
    if args.skip_bridge:
        print("\n  [WARN] --skip-bridge: this build has no Neonize engine.")
        shutil.rmtree(BRIDGE_OUTDIR, ignore_errors=True)    # no stale bridge from an earlier build
        return
    step("2b/8  Freezing the Neonize bridge")
    if freezing is not None:
        freezing.finish("Freezing the Neonize bridge")
        return
    from winzapp_tools import bridge_build

    try:
        frozen = bridge_build.build(ROOT_DIR, BRIDGE_OUTDIR, base_python=PYTHON_CMD)
    except (bridge_build.BridgeBuildError, subprocess.CalledProcessError) as error:
        print(f"\n[ERROR] Could not freeze the Neonize bridge: {error}")
        print("        (use --skip-bridge for a build without the Neonize engine)")
        sys.exit(1)
    print(f"  -> {frozen}")

# -- Step 3: Assemble staging dir (onedir only) -----------------------------

def stage_bundled_bass_core(client_dir, lib_dir):
    """Put client/lib/bass.dll (BASS 2.4.18) over sound_lib's 2.4.16 in lib/.

    Run after sound_lib's DLL set is copied into lib/. The installed app points
    sound_lib at lib/ (core/sound_system.py, _prefer_bundled_bass_dlls), so this
    copy is the core every stream plays on. Returns whether it was staged."""
    src = os.path.join(client_dir, "lib", "bass.dll")
    if not os.path.isfile(src):
        print("  [WARN] bass.dll not found in client/lib — sound_lib's own BASS core ships")
        return False
    shutil.copy2(src, os.path.join(lib_dir, "bass.dll"))
    print("  -> lib/bass.dll (from client/lib)")
    return True


def assemble_staging():
    from pathlib import Path
    from winzapp_tools.translation_build import prepare_runtime

    prepare_runtime(Path(ROOT_DIR), Path(BUILD_DIR) / "languages")
    step("3/8  Assembling staging distribution")

    if os.path.isdir(STAGING_DIR):
        shutil.rmtree(STAGING_DIR)
    os.makedirs(STAGING_DIR)

    shutil.copy2(PYINST_EXE, os.path.join(STAGING_DIR, "WinZapp.exe"))
    print(f"  -> WinZapp.exe")

    if os.path.isdir(PYINST_INTERNAL):
        dst_internal = os.path.join(STAGING_DIR, "_internal")
        shutil.copytree(PYINST_INTERNAL, dst_internal)
        count = sum(1 for _, _, fs in os.walk(dst_internal) for _ in fs)
        print(f"  -> _internal/  ({count} files)")
    else:
        print("  [WARN] _internal/ directory not found in PyInstaller output")

    lib_dir = os.path.join(STAGING_DIR, "lib")
    os.makedirs(lib_dir)
    dll_count = 0
    if os.path.isdir(SOUND_LIB_X64):
        for fname in os.listdir(SOUND_LIB_X64):
            if fname.lower().endswith(".dll"):
                shutil.copy2(os.path.join(SOUND_LIB_X64, fname),
                             os.path.join(lib_dir, fname))
                dll_count += 1
    if os.path.isdir(AO2_LIB):
        for fname in os.listdir(AO2_LIB):
            if fname.lower().endswith(".dll"):
                shutil.copy2(os.path.join(AO2_LIB, fname),
                             os.path.join(lib_dir, fname))
                dll_count += 1
    stage_bundled_bass_core(CLIENT_DIR, lib_dir)
    # libopus for OGG Opus encoding (client/core/ogg_opus.py)
    if OPUS_DLL:
        shutil.copy2(OPUS_DLL, os.path.join(lib_dir, "libopus-0.dll"))
        dll_count += 1
        print(f"  -> lib/libopus-0.dll")
    else:
        print("  [WARN] libopus-0.dll not found — voice message encoding will fail")
    # libspeexdsp for the "Medium (SpeexDSP)" voice-note noise reduction
    # (client/core/classic_noise_reduction.py). The Windows workflow copies it
    # from MSYS2 into client/lib/; without it that engine falls back to the gate.
    _speex_dll = os.path.join(CLIENT_DIR, "lib", "libspeexdsp-1.dll")
    if os.path.isfile(_speex_dll):
        shutil.copy2(_speex_dll, os.path.join(lib_dir, "libspeexdsp-1.dll"))
        dll_count += 1
        print("  -> lib/libspeexdsp-1.dll")
    else:
        print("  [WARN] libspeexdsp-1.dll not found in client/lib — the SpeexDSP noise reduction will use the gate")
    # bassopus.dll for sound_lib BASS_PluginLoad
    _bassopus_candidates = [
        os.path.join(CLIENT_DIR, "lib", "bassopus.dll"),
        os.path.join(CLIENT_DIR, "lib", "bass_opus.dll"),
    ]
    _bassopus_copied = False
    for _bsrc in _bassopus_candidates:
        if os.path.isfile(_bsrc):
            shutil.copy2(_bsrc, os.path.join(lib_dir, "bassopus.dll"))
            dll_count += 1
            print(f"  -> lib/bassopus.dll (from {os.path.basename(_bsrc)})")
            _bassopus_copied = True
            break
    if not _bassopus_copied:
        print("  [WARN] bassopus.dll not found in client/lib — OGG Opus audio playback will fail")

    # Copy ffmpeg binary to staging/lib/ to support audio conversion on remote API setups
    ffmpeg = ffmpeg_exe()
    if ffmpeg:
        shutil.copy2(ffmpeg, os.path.join(lib_dir, "ffmpeg.exe"))
        print(f"  -> lib/ffmpeg.exe")
    else:
        print("  [WARN] ffmpeg binary not found — remote API setups will not be able to convert audio messages")

    print(f"  -> lib/  ({dll_count} DLLs total)")

    sounds_src = os.path.join(CLIENT_DIR, "sounds")
    shutil.copytree(sounds_src, os.path.join(STAGING_DIR, "sounds"))
    sounds_count = len(os.listdir(sounds_src))
    print(f"  -> sounds/  ({sounds_count} files)")

    langs_src = os.path.join(BUILD_DIR, "languages")
    shutil.copytree(langs_src, os.path.join(STAGING_DIR, "languages"))
    langs_count = sum(len(files) for _root, _dirs, files in os.walk(langs_src))
    print(f"  -> languages/  ({langs_count} files)")

    data_dir = os.path.join(STAGING_DIR, "data")
    os.makedirs(data_dir)
    shutil.copy2(SETTINGS_DEFAULT, os.path.join(data_dir, "settings_default.json"))
    print(f"  -> data/settings_default.json")
    if os.path.isdir(HELP_GUIDE_DIR):
        shutil.copytree(HELP_GUIDE_DIR, os.path.join(data_dir, "help_guide"))
        print(f"  -> data/help_guide/  ({len(os.listdir(HELP_GUIDE_DIR))} files)")

    # wpp_minimum_version.txt (plain text, just the version string) feeds
    # MainWindow.ensure_wpp_version() — see its own docstring for why this
    # is a dedicated file rather than a bundled .env: only build-windows.yml
    # writes it, so it's absent (silently skipped) on any local/dev build.
    wpp_min_version_file = os.path.join(CLIENT_DIR, "wpp_minimum_version.txt")
    if os.path.isfile(wpp_min_version_file):
        shutil.copy2(wpp_min_version_file, os.path.join(STAGING_DIR, "wpp_minimum_version.txt"))
        print(f"  -> wpp_minimum_version.txt")

    changelog_files = glob.glob(os.path.join(CLIENT_DIR, "changelog_*.txt"))
    for src in changelog_files:
        shutil.copy2(src, os.path.join(STAGING_DIR, os.path.basename(src)))
    print(f"  -> changelog_*.txt  ({len(changelog_files)} files)")

    frozen_bridge = os.path.join(BRIDGE_OUTDIR, "dist", "neonize_bridge")
    if stages_node(os.path.isdir(frozen_bridge)):
        node_dst = os.path.join(STAGING_DIR, "node")
        shutil.copytree(NODE_DIR, node_dst,
                        ignore=shutil.ignore_patterns("corepack"))
        node_count = sum(1 for _, _, fs in os.walk(node_dst) for _ in fs)
        print(f"  -> node/  ({node_count} files)")
    else:
        print("  -> node/  (not bundled: downloaded when WPPConnect is chosen)")

    git_src = os.path.join(CLIENT_DIR, "git")
    if os.path.isdir(git_src):
        git_dst = os.path.join(STAGING_DIR, "git")
        shutil.copytree(git_src, git_dst)
        git_count = sum(1 for _, _, fs in os.walk(git_dst) for _ in fs)
        print(f"  -> git/   ({git_count} files)")

    if os.path.isdir(frozen_bridge):
        from winzapp_tools import bridge_build

        bridge_count = bridge_build.stage(frozen_bridge, STAGING_DIR)
        print(f"  -> neonize_bridge/  ({bridge_count} files)")
    elif not args.skip_bridge:
        print("\n[ERROR] The frozen Neonize bridge is missing from the build output.")
        sys.exit(1)

    api_dst = os.path.join(STAGING_DIR, "api")
    os.makedirs(api_dst)
    api_count = 0
    for abs_path, rel_path in walk_dir(API_DIR,
                                       exclude_top_dirs=API_EXCLUDE_DIRS,
                                       exclude_top_files=API_EXCLUDE_FILES,
                                       exclude_sub_dirs=API_EXCLUDE_SUB_DIRS):
        dst = os.path.join(api_dst, rel_path.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(abs_path, dst)
        api_count += 1

    sha_src = os.path.join(API_DIR, ".commit_sha")
    if os.path.isfile(sha_src):
        shutil.copy2(sha_src, os.path.join(api_dst, ".commit_sha"))
        print("  -> api/.commit_sha copied to staging")

    custom_src_count = 0
    for rel_path in API_CUSTOM_SRC_FILES:
        src_path = os.path.join(API_DIR, rel_path.replace("/", os.sep))
        if not os.path.isfile(src_path):
            print(f"  [WARN] custom api source file missing: {rel_path}")
            continue
        dst = os.path.join(api_dst, rel_path.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src_path, dst)
        api_count += 1
        custom_src_count += 1
    print(f"  -> api/  ({api_count} files, including {custom_src_count} custom src/ patch files)")

    patches_dst = os.path.join(STAGING_DIR, "api_patches")
    API_PATCHES_DIR = os.path.join(CLIENT_DIR, "api_patches")
    if os.path.isdir(API_PATCHES_DIR):
        shutil.copytree(API_PATCHES_DIR, patches_dst)
        patches_count = sum(len(fs) for _, _, fs in os.walk(patches_dst))
    else:
        print(f"  [WARN] client/api_patches/ not found — falling back to client/api/src/")
        os.makedirs(patches_dst)
        patches_count = 0
        for rel_path in API_CUSTOM_SRC_FILES:
            src_path = os.path.join(API_DIR, rel_path.replace("/", os.sep))
            if not os.path.isfile(src_path):
                continue
            dst = os.path.join(patches_dst, rel_path.replace("/", os.sep))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src_path, dst)
            patches_count += 1
    print(f"  -> api_patches/  ({patches_count} reference patch files)")

# -- Step 4-7: Installer (onedir only) -------------------------------------

def compile_uninstaller():
    step("4/8  Compiling uninstaller")
    run([
        WINDRES_CMD, "--codepage", "65001",
        os.path.join(INSTALLER_DIR, "uninstaller.rc"),
        "-o", UNINSTALLER_RES,
        "--include-dir", INSTALLER_DIR,
    ])
    run([
        GCC_CMD, "-finput-charset=UTF-8", "-fwide-exec-charset=UTF-16LE",
        os.path.join(INSTALLER_DIR, "uninstaller.c"),
        UNINSTALLER_RES, "-o", UNINSTALLER_EXE, "-mwindows",
        "-I", INSTALLER_DIR,
        "-lole32", "-lshell32", "-lcomctl32", "-lshlwapi", "-ladvapi32",
    ])
    print(f"  -> {UNINSTALLER_EXE}")
    compile_update_guard()


def compile_update_guard():
    """The updater's guardian and exit notice, a native program instead of
    the PowerShell + Add-Type script antivirus engines took for a trojan
    (issue #968). Into staging, so every package of this build carries it."""
    target = os.path.join(STAGING_DIR, UPDATE_GUARD_EXE_NAME)
    run([
        WINDRES_CMD, "--codepage", "65001",
        os.path.join(INSTALLER_DIR, "update_guard.rc"),
        "-o", UPDATE_GUARD_RES,
        "--include-dir", INSTALLER_DIR,
    ])
    run([
        GCC_CMD, "-O2", "-municode", "-mwindows",
        os.path.join(INSTALLER_DIR, "update_guard.c"),
        UPDATE_GUARD_RES, "-o", target, "-lshell32",
    ])
    print(f"  -> {target}")

def create_payload_zip():
    step("5/8  Creating payload ZIP (ZIP_DEFLATED)")
    count = 0
    # Not shared with the portable zip: that one nests everything under
    # "WinZapp/" and has no uninstall.exe, and zipfile cannot rename an entry
    # without recompressing it. Compressing twice costs ~15 s on the real tree.
    with zipfile.ZipFile(PAYLOAD_ZIP, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=PAYLOAD_COMPRESSLEVEL) as zf:
        for abs_path, rel_path in walk_dir(STAGING_DIR):
            zf.write(abs_path, rel_path)
            count += 1
        zf.write(UNINSTALLER_EXE, "uninstall.exe")
        count += 1
    size_mb = os.path.getsize(PAYLOAD_ZIP) / (1024 * 1024)
    print(f"  -> {PAYLOAD_ZIP}  ({size_mb:.1f} MB, {count} entries)")

def compile_installer_stub():
    step("6/8  Compiling installer stub")
    run([
        WINDRES_CMD, "--codepage", "65001",
        os.path.join(INSTALLER_DIR, "installer.rc"),
        "-o", INSTALLER_RES,
        "--include-dir", INSTALLER_DIR,
    ])
    run([
        GCC_CMD, "-finput-charset=UTF-8", "-fwide-exec-charset=UTF-16LE",
        os.path.join(INSTALLER_DIR, "installer.c"),
        os.path.join(INSTALLER_DIR, "zipextract.c"),
        INSTALLER_RES, "-o", INSTALLER_STUB, "-mwindows",
        "-I", INSTALLER_DIR,
        "-l:libz.a",   # static: no zlib DLL to ship beside the installer
        "-lole32", "-lshell32", "-lcomctl32", "-lshlwapi", "-ladvapi32", "-luuid",
    ])
    print(f"  -> {INSTALLER_STUB}")

def append_zip_to_stub():
    step("7/8  Appending payload to installer stub")
    os.makedirs(DIST_DIR, exist_ok=True)
    with open(INSTALLER_OUT, "wb") as out:
        with open(INSTALLER_STUB, "rb") as stub:
            shutil.copyfileobj(stub, out)
        with open(PAYLOAD_ZIP, "rb") as payload:
            shutil.copyfileobj(payload, out)
    size_mb = os.path.getsize(INSTALLER_OUT) / (1024 * 1024)
    print(f"  -> {INSTALLER_OUT}  ({size_mb:.1f} MB)")

# -- Step 8: Create portable ZIP -------------------------------------------

def create_portable_zip():
    step("8/8  Creating portable WinZapp.zip")
    os.makedirs(DIST_DIR, exist_ok=True)

    if ONEFILE:
        count = 0
        with zipfile.ZipFile(PORTABLE_ZIP, "w", compression=zipfile.ZIP_DEFLATED,
                             compresslevel=6) as zf:
            zf.write(ONEFILE_EXE, "WinZapp/WinZapp.exe")
            count += 1
        size_mb = os.path.getsize(PORTABLE_ZIP) / (1024 * 1024)
        print(f"  -> {PORTABLE_ZIP}  ({size_mb:.1f} MB, {count} entries)")
    else:
        count = 0
        with zipfile.ZipFile(PORTABLE_ZIP, "w", compression=zipfile.ZIP_DEFLATED,
                             compresslevel=6) as zf:
            for abs_path, rel_path in walk_dir(STAGING_DIR):
                zf.write(abs_path, "WinZapp/" + rel_path)
                count += 1
        size_mb = os.path.getsize(PORTABLE_ZIP) / (1024 * 1024)
        print(f"  -> {PORTABLE_ZIP}  ({size_mb:.1f} MB, {count} entries)")

# -- The onedir build, in order --------------------------------------------

def build_onedir():
    check_tools()
    server = start_server()
    if server is None:
        check_server()                  # may rebuild it: before anything runs beside it
    freezing = start_neonize_bridge()
    pyinstaller_compile()
    if server is not None:
        check_server(server)            # the staging is the first to read it
    freeze_neonize_bridge(freezing)
    assemble_staging()
    compile_uninstaller()
    # Two zips of the same finished staging folder; zlib compresses outside
    # the GIL. result() raises here what stopped the portable one.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="portable-zip") as pool:
        portable = pool.submit(create_portable_zip)
        create_payload_zip()
        compile_installer_stub()
        append_zip_to_stub()
        portable.result()

# -- Main --------------------------------------------------------------------

if __name__ == "__main__":
    mode_str = "onefile" if ONEFILE else "onedir"
    print(f"\nWinZapp Build Script — PyInstaller ({mode_str})")
    print("=" * 60)

    ensure_build_assets()

    if ONEFILE:
        check_tools()
        check_server()
        pyinstaller_compile()
        create_portable_zip()
        print(f"\n{'='*60}")
        print(f"  Onefile build complete!")
        print(f"  WinZapp.exe : {ONEFILE_EXE}")
        print(f"  Portable    : {PORTABLE_ZIP}")
        print(f"{'='*60}\n")
    else:
        build_onedir()
        print(f"\n{'='*60}")
        print(f"  Build complete!")
        print(f"  Installer  : {INSTALLER_OUT}")
        print(f"  Portable   : {PORTABLE_ZIP}")
        print(f"{'='*60}\n")
