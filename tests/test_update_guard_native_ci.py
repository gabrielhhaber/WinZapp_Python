"""CI-only OS acceptance with synthetic files, never the installed application.

Real process/lock tests deliberately run only on GitHub's Windows runner.
The local default skips before any native call or process creation. Polling
here is bounded integration synchronization, not a unit-test timeout delay.

The guardian is installer/update_guard.c, compiled here with gcc (a runner
without it fails: nothing else runs this C code). Only its
``guard`` mode runs: ``notice`` shows a message box, and tests open no window.
"""
import contextlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from core import update_file_lease as lease
from core.update_guard_process import GUARD_EXE
from core.update_install_guard import batch_done, batch_gate, guard_paths, read_signal, write_signal

SOURCE = Path(__file__).resolve().parents[1] / "installer" / "update_guard.c"


def _on_runner():
    return (os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("RUNNER_OS") == "Windows")


pytestmark = [
    pytest.mark.skipif(not _on_runner(), reason="native updater acceptance is GitHub Windows CI only"),
    # One worker compiles the guardian; spread out, each of them would.
    pytest.mark.xdist_group("update_guard_native"),
]


def _close_owned_child(kernel, handle):
    """Teardown must also work when the job-under-test failed to kill it."""
    try:
        if kernel.WaitForSingleObject(handle, 0) != 0:
            assert kernel.TerminateProcess(handle, 1), "could not stop the synthetic owned child"
            assert kernel.WaitForSingleObject(handle, 10000) == 0, "owned child did not stop"
    finally:
        kernel.CloseHandle(handle)


def _until(condition):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.05)
    pytest.fail("synthetic guardian did not reach the expected state within 30 seconds")


@pytest.fixture(scope="module")
def guard_exe(tmp_path_factory):
    if not _on_runner():
        raise RuntimeError("native helper is restricted to GitHub Windows CI")
    if shutil.which("gcc") is None:
        pytest.fail("gcc is not on the runner: the guardian's C code would go untested")
    exe = tmp_path_factory.mktemp("guard") / GUARD_EXE
    result = subprocess.run(["gcc", "-Wall", "-O2", "-municode", "-mwindows", str(SOURCE),
                             "-o", str(exe), "-lshell32"],
                            capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stderr
    return str(exe)


@contextlib.contextmanager
def _guardian(guard_exe, root, body, package=""):
    if not _on_runner():
        raise RuntimeError("native helper is restricted to GitHub Windows CI")
    paths = guard_paths(str(root), "a" * 32)
    log = str(root / "installer.log")
    batch = root / "installer.bat"
    batch.write_text("@echo off\nsetlocal EnableDelayedExpansion\n"
                     + batch_gate(paths, log) + body + "\nexit /b 0\n", encoding="ascii")
    args = [guard_exe, "guard", str(batch), paths["lock"], paths["ready"], paths["diagnostic"]]
    proc = subprocess.Popen(args + ([package] if package else []),
                            creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        _until(lambda: read_signal(paths["ready"]).startswith("ready:") or proc.poll() is not None)
        assert proc.poll() is None, read_signal(paths["diagnostic"])
        assert read_signal(paths["ready"]) == f"ready:{proc.pid}"
        yield proc, paths
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def test_the_guardian_takes_paths_with_spaces_and_accents(guard_exe, tmp_path):
    # The updater hands over 8.3 paths where it can, but a space always gets
    # through, and an accent does on a volume without short names.
    root = tmp_path / "João da Silva"
    root.mkdir()
    home = root / "guard folder"
    home.mkdir()
    exe = shutil.copy(guard_exe, home / GUARD_EXE)
    # The batch stays ASCII (its own paths are 8.3 in production): only what
    # the program receives on its command line is under test.
    paths = guard_paths(str(root), "a" * 32)
    batch = root / "the installer.bat"
    batch.write_text("@exit /b 7\n", encoding="ascii")
    proc = subprocess.run([exe, "guard", str(batch), paths["lock"], paths["ready"],
                           paths["diagnostic"]],
                          creationflags=subprocess.CREATE_NO_WINDOW, timeout=60)
    assert proc.returncode == 7, read_signal(paths["diagnostic"])
    assert read_signal(paths["ready"]).startswith("ready:")
    assert read_signal(paths["diagnostic"]) == "completed:7"


@pytest.mark.parametrize("decision", ["commit", "abort"])
def test_native_child_cannot_write_before_a_grant_and_reports_completion(guard_exe, tmp_path, decision):
    destination = tmp_path / "synthetic-payload.txt"
    paths = guard_paths(str(tmp_path), "a" * 32)
    body = f'> "{destination}" echo synthetic\n' + batch_done(paths, "success")
    with _guardian(guard_exe, tmp_path, body) as (proc, actual):
        assert lease.lease_busy(actual["lock"])
        assert not destination.exists()
        write_signal(actual[decision], decision)
        assert proc.wait(timeout=15) == (0 if decision == "commit" else 1)
        assert destination.exists() is (decision == "commit")
        assert read_signal(actual["done"]) == ("success" if decision == "commit" else "aborted")
        assert read_signal(actual["diagnostic"]) == ("completed:0" if decision == "commit" else "completed:1")
        assert not lease.lease_busy(actual["lock"])


def test_native_guardian_takes_the_package_lease_before_the_parent_releases_it(guard_exe, tmp_path):
    package = tmp_path / "winzapp_ext_synthetic"
    package.mkdir()
    lease.hold_package(str(package))
    paths = guard_paths(str(tmp_path), "a" * 32)
    try:
        with _guardian(guard_exe, tmp_path, batch_done(paths, "success"),
                       lease.package_lock_path(str(package))) as (proc, actual):
            lease.release_package(str(package))
            assert lease.package_busy(str(package))
            write_signal(actual["commit"], "commit")
            assert proc.wait(timeout=15) == 0
            assert not lease.package_busy(str(package))
    finally:
        lease.release_package(str(package))


def _kernel():
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel.TerminateProcess.restype = wintypes.BOOL
    return kernel


def _owned_child(tmp_path):
    identity = tmp_path / "owned-child.pid"
    child = tmp_path / "owned-child.py"
    child.write_text(f"import os, time\nopen(r'{identity}', 'w').write(str(os.getpid()))\n"
                     "time.sleep(120)\n", encoding="utf-8")
    return identity, f'"{sys.executable}" "{child}"\n'


@pytest.mark.parametrize("ending", ["guardian_killed", "batch_left_it_running"])
def test_the_owned_grandchild_never_outlives_the_guardian(guard_exe, tmp_path, ending):
    identity, line = _owned_child(tmp_path)
    # "start" leaves the child running after the batch ends: the guardian must
    # still stop it before it lets the lock go.
    body = line if ending == "guardian_killed" else (
        'start "" /b ' + line
        + f':WAIT_CHILD\nif not exist "{identity}" (\n'
          "    timeout /t 1 /nobreak >NUL\n    goto WAIT_CHILD\n)\n")
    with _guardian(guard_exe, tmp_path, body) as (proc, paths):
        write_signal(paths["commit"], "commit")
        _until(lambda: read_signal(str(identity)).isdecimal())
        kernel = _kernel()
        # Hold this exact child's handle before the guardian ends: no PID
        # scanning/reuse assumptions, no foreign processes or installations.
        handle = kernel.OpenProcess(0x00100000 | 0x0001, False, int(identity.read_text()))
        assert handle
        try:
            if ending == "guardian_killed":
                proc.kill()
            proc.wait(timeout=10)
            assert kernel.WaitForSingleObject(handle, 10000) == 0
        finally:
            _close_owned_child(kernel, handle)
        assert not lease.lease_busy(paths["lock"])
