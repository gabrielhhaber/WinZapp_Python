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
import threading
import time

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


def _briefly(_n):
    """For a run a test keeps from working: every try is waited for."""
    time.sleep(0.1)


def _patiently(_n):
    """For a run that must work. Without a real wait its tries were over in
    milliseconds, while an antivirus still read the files just written."""
    time.sleep(1)


def _run(tmp_path, source, install, on_wait=_briefly, edit=None):
    """Run the update. *on_wait(n)* is called in place of its n-th 5 s wait,
    with the script stopped there."""
    script = updater._build_installer_script(
        str(source), str(install), str(install / "WinZapp.exe"), str(install.parent / "install.log"),
        str(install / "update_failed.marker"), pid=2 ** 31 - 1, api_port=6300, relaunch_app=False)
    # The waits are for programs that let go of a file.
    waiting, go_on = tmp_path / "waiting", tmp_path / "go_on"
    hook = tmp_path / "wait.bat"
    hook.write_text(f'@echo off\necho.> "{waiting}"\n:W\nif not exist "{go_on}" goto W\n'
                    f'del "{go_on}"\n', encoding="ascii", newline="\r\n")
    kept = []
    for line in script.split("\n"):
        if line.strip().startswith("timeout /t 5"):
            line = f'call "{hook}"'
        elif line.strip().startswith(("timeout /t", "tasklist /M")):
            continue
        kept.append(line)
    if edit:
        kept = edit(kept)
    bat = tmp_path / "update.bat"
    bat.write_text("\n".join(kept), encoding="ascii", newline="\r\n")
    process = subprocess.Popen(["cmd.exe", "/c", str(bat)], creationflags=0x08000000,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    try:
        waits, limit = 0, time.monotonic() + 90
        while process.poll() is None:
            assert time.monotonic() < limit, "the script does not end"
            if waiting.exists() and not go_on.exists():
                try:
                    waiting.unlink()
                except PermissionError:
                    continue   # the hook is still writing it
                waits += 1
                on_wait(waits)
                go_on.write_text("")
            time.sleep(0.01)
    finally:
        process.kill()
        process.wait()
    # Not the exit code: a script that deleted itself always ends with 1.
    said = (install.parent / "install.log").read_text(errors="replace")
    if "xcopy OK" in said:
        return True
    # pytest shows it with the failure: without it a CI report is only "False".
    print(f"install.log of the run that did not work:\n{said}\n{_leftovers(install)}")
    return False


@pytest.fixture
def trees(tmp_path):
    source = _tree(tmp_path / "ext" / "WinZapp", "new")
    install = _tree(tmp_path / "install", "old")
    (install / "_internal" / "gone.pyd").write_text("old")   # a file the new version dropped
    return source, install


@windows_only
def test_a_finished_update_replaces_everything_and_leaves_nothing_behind(tmp_path, trees):
    source, install = trees
    assert _run(tmp_path, source, install, _patiently)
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


TRIES = update_core_swap.TRIES


@windows_only
def test_the_way_back_is_tried_as_often_as_the_swap(tmp_path, trees):
    """WinZapp.exe refuses the swap after _internal was already replaced, and
    then the new _internal refuses to leave: one try left the old exe over it."""
    source, install = trees
    held = [_open(install / "WinZapp.exe", share=1)]

    def on_wait(n):
        if n == 1:
            held.append(_open(install / "_internal" / "base.zip", share=1))
        elif n == TRIES + 1:   # the way back has failed twice by now
            held.pop()()
    try:
        assert not _run(tmp_path, source, install, on_wait)
    finally:
        for release in held:
            release()
    after = _read(install)
    assert {after[name] for name in CORE} == {"old"}
    assert _leftovers(install) == []


@windows_only
def test_what_completes_a_pair_is_kept_when_the_way_back_fails(tmp_path, trees):
    source, install = trees
    held = [_open(install / "WinZapp.exe", share=1)]

    def on_wait(n):
        if n == 1:
            held.append(_open(install / "_internal" / "base.zip", share=1))
    try:
        assert not _run(tmp_path, source, install, on_wait)
    finally:
        for release in held:
            release()
    old, = install.glob("_internal.old*")
    assert (old / "PIL" / "_imaging.pyd").read_text() == "old"
    assert (install / "WinZapp.exe.new").exists()
    assert "could not be put back" in (install.parent / "install.log").read_text(errors="replace")
    # Trying the update again repairs it.
    assert _run(tmp_path, source, install, _patiently)
    assert set(_read(install).values()) == {"new"} and _leftovers(install) == []


@windows_only
def test_a_file_busy_for_a_moment_does_not_end_the_update(tmp_path, trees):
    source, install = trees
    _tree(install / "_internal.new", "half", ("base.zip",))
    held = [_open(install / "_internal.new" / "base.zip", share=1)]
    waits = []

    def on_wait(n):
        waits.append(n)
        if held:
            held.pop()()
    assert _run(tmp_path, source, install, on_wait)
    assert waits and set(_read(install).values()) == {"new"}


@windows_only
def test_a_file_an_antivirus_reads_for_a_while_does_not_end_the_update(tmp_path, trees):
    source, install = trees
    release = _open(install / "_internal" / "base.zip", share=1)
    timer = threading.Timer(1.5, release)
    timer.start()
    try:
        assert _run(tmp_path, source, install, _patiently)
    finally:
        timer.join()
    assert set(_read(install).values()) == {"new"}


@windows_only
def test_a_path_with_a_caret_is_updated(tmp_path):
    """Delayed expansion drops the ^ of a path that shares its line with a "!"."""
    base = tmp_path / "a^b (c)"
    source = _tree(base / "ext" / "WinZapp", "new")
    install = _tree(base / "in^stall", "old")
    assert _run(tmp_path, source, install, _patiently)
    assert set(_read(install).values()) == {"new"} and _leftovers(install) == []


def test_robocopy_never_waits_by_itself():
    """Its /R is per file: on a full disk, a minute for each one of _internal,
    past the 30 minutes the waiter outside gives the script."""
    script = update_core_swap.stage_lines("source", "install", "log")
    line, = [line for line in script.split("\n") if line.startswith("robocopy")]
    assert "/R:0" in line


@windows_only
def test_an_update_after_an_interrupted_one_still_works(tmp_path, trees):
    source, install = trees
    _tree(install / "_internal.new", "half", ("PIL/_imaging.pyd", "stale.pyd"))
    _tree(install / "_internal.old123", "older", ("PIL/_imaging.pyd",))
    assert _run(tmp_path, source, install, _patiently)
    assert set(_read(install).values()) == {"new"}
    assert not (install / "_internal" / "stale.pyd").exists()
    assert _leftovers(install) == []


@windows_only
def test_a_leftover_with_the_drawn_name_does_not_end_the_update(tmp_path, trees):
    """Two runs started within one second draw the same %RANDOM%: the second
    one's rename met the first one's leftover, on every try."""
    source, install = trees
    _tree(install / "_internal.old1", "older", ("PIL/_imaging.pyd",))

    def count_instead_of_drawing(lines):
        drawn = "set WZ_OLD=.old%RANDOM%%RANDOM%"
        assert lines.count(drawn) == 1
        at = lines.index(drawn)
        return lines[:at] + ["set /a WZ_N+=1", "set WZ_OLD=.old%WZ_N%"] + lines[at + 1:]

    assert _run(tmp_path, source, install, _patiently, count_instead_of_drawing)
    assert set(_read(install).values()) == {"new"} and _leftovers(install) == []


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
