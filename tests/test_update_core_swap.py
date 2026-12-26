"""An update never leaves WinZapp.exe and _internal from two versions.

A user's WinZapp ended at start with "The _imaging extension was built for
another version of Pillow or PIL (core 12.3.0, Pillow 13.0.0)": the xcopy had
written the new WinZapp.exe and stopped at a busy lib\\bass.dll before it
reached _internal. The script now runs here for real, on synthetic files, with
a console that has no window.
"""

import os
import subprocess
import sys

import pytest

import updater
from core import update_core_swap

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="runs cmd.exe")

FILES = ("WinZapp.exe", "uninstall.exe", "_internal/PIL/_imaging.pyd", "_internal/base.zip",
         "api/a.js", "lib/bass.dll", "neonize_bridge/_internal/x.dll", "neonize_bridge/WinZapp.exe",
         "sounds/x.wav")
CORE = ("WinZapp.exe", "_internal/PIL/_imaging.pyd", "_internal/base.zip")


def _tree(root, tag, files=FILES):
    for name in files:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(tag)
    return root


def _read(root):
    return {name: (root / name).read_text() if (root / name).exists() else None for name in FILES}


def _leftovers(root):
    return sorted(p.name for p in root.iterdir() if ".new" in p.name or ".old" in p.name)


def _open(path, share):
    """Hold *path* open as another program would (a directory too)."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                              wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    handle = k.CreateFileW(str(path), 0x80000000, share, None, 3, 0x02000000, None)
    assert handle != wintypes.HANDLE(-1).value
    return lambda: k.CloseHandle(wintypes.HANDLE(handle))


def _run(tmp_path, source, install):
    script = updater._build_installer_script(
        str(source), str(install), str(install / "WinZapp.exe"), str(tmp_path / "install.log"),
        str(install / "update_failed.marker"), pid=2 ** 31 - 1, api_port=6300, relaunch_app=False)
    # The waits are for programs that let go of a file; nothing does here.
    kept = [line for line in script.split("\n")
            if not line.strip().startswith(("timeout /t", "tasklist /M"))]
    bat = tmp_path / "update.bat"
    bat.write_text("\n".join(kept).replace("/R:12 /W:5", "/R:1 /W:0"), encoding="ascii", newline="\r\n")
    subprocess.run(["cmd.exe", "/c", str(bat)], creationflags=0x08000000,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=60)
    # Not the exit code: a script that deleted itself always ends with 1.
    return "xcopy OK" in (tmp_path / "install.log").read_text(errors="replace")


@pytest.fixture
def trees(tmp_path):
    source = _tree(tmp_path / "ext" / "WinZapp", "new")
    install = _tree(tmp_path / "install", "old")
    (install / "_internal" / "gone.pyd").write_text("old")   # a file the new version dropped
    return source, install


@windows_only
def test_a_finished_update_replaces_everything_and_leaves_nothing_behind(tmp_path, trees):
    source, install = trees
    assert _run(tmp_path, source, install)
    assert set(_read(install).values()) == {"new"}
    assert not (install / "_internal" / "gone.pyd").exists()
    assert _leftovers(install) == []
    assert not (install / "update_failed.marker").exists()


@windows_only
def test_a_busy_file_of_another_folder_leaves_the_pair_of_the_old_version(tmp_path, trees):
    """The report: this exact lock used to leave the new exe and the old pyd."""
    source, install = trees
    release = _open(install / "lib" / "bass.dll", share=1)
    try:
        assert not _run(tmp_path, source, install)
    finally:
        release()
    after = _read(install)
    assert {after[name] for name in CORE} == {"old"}
    assert _leftovers(install) == []
    assert (install / "update_failed.marker").exists()
    assert set(_read(source).values()) == {"new"}   # the package is whole again


@windows_only
@pytest.mark.parametrize("busy", ["_internal/PIL/_imaging.pyd", "WinZapp.exe"])
def test_a_core_in_use_is_put_back_whole(tmp_path, trees, busy):
    source, install = trees
    release = _open(install / busy, share=1)
    try:
        assert not _run(tmp_path, source, install)
    finally:
        release()
    after = _read(install)
    assert {after[name] for name in CORE} == {"old"}
    assert _leftovers(install) == []


@windows_only
def test_an_update_after_an_interrupted_one_still_works(tmp_path, trees):
    source, install = trees
    _tree(install / "_internal.new", "half", ("PIL/_imaging.pyd", "stale.pyd"))
    _tree(install / "_internal.old123", "older", ("PIL/_imaging.pyd",))
    assert _run(tmp_path, source, install)
    assert set(_read(install).values()) == {"new"}
    assert not (install / "_internal" / "stale.pyd").exists()
    assert _leftovers(install) == []


@windows_only
def test_a_package_without_its_core_changes_nothing(tmp_path, trees):
    source, install = trees
    (source / "WinZapp.exe").unlink()
    assert not _run(tmp_path, source, install)
    assert set(_read(install).values()) == {"old"}


def test_a_failed_staging_reports_the_installation_as_unchanged():
    from core.update_install_guard import guard_paths
    script = updater._build_installer_script(
        "stage", "install", "WinZapp.exe", "log", "failed.marker", 111, 6300,
        relaunch_handoff="handoff", install_guard=guard_paths("root", "a" * 32),
        result_path="result.marker", run_id="b" * 32)
    branch = script.split("\n:CORE_STAGE_FAILED\n", 1)[1].split(":PARENT_TIMEOUT\n", 1)[0]
    assert "echo unchanged" in branch and "failed:" + "b" * 32 in branch
    # Nothing is written to the installation before the staging is complete.
    assert script.rindex("goto CORE_STAGE_FAILED") < script.index("set WZ_COPY_STARTED=1")


def test_the_pair_is_swapped_only_after_a_copy_that_worked():
    script = update_core_swap.swap_lines("install", "log")
    assert script.startswith('if not "!XCOPY_RESULT!"=="0" goto CORE_SWAP_END\n')
