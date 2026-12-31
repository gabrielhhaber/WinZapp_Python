"""Build steps that run beside the others: the child process itself, and who
waits for whom in each build script. Nothing is built: the scripts' functions
are loaded by AST (importing build.py downloads native assets)."""

import argparse
import io
import os
import subprocess
import sys
import tarfile
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from tests.test_gettext_build import load_build_function
from winzapp_tools import background_command as bc
from winzapp_tools import bridge_build


def _start(tmp_path, code, **kw):
    kw.setdefault("at_exit", lambda *a: None)
    return bc.BackgroundCommand([sys.executable, "-c", code], str(tmp_path / "logs" / "step.log"), **kw)


class TestTheCommand:
    def test_its_output_is_shown_whole_when_it_is_collected(self, tmp_path):
        shown = []
        step = _start(tmp_path, "import sys; print('out', flush=True); print('err', file=sys.stderr)")
        step.finish("the step", output=shown.append)
        assert b"".join(shown).split() == [b"out", b"err"]

    def test_a_failure_shows_the_output_and_stops_the_build(self, tmp_path):
        shown = []
        step = _start(tmp_path, "print('why it failed'); raise SystemExit(3)")
        with pytest.raises(SystemExit, match=r"the step failed \(exit 3\)"):
            step.finish("the step", output=shown.append)
        assert b"why it failed" in shown[0]

    def test_a_build_that_stops_early_does_not_leave_it_running(self, tmp_path):
        ends = []
        step = _start(tmp_path, "import time; time.sleep(60)", at_exit=lambda *call: ends.append(call))
        [(end, process)] = ends
        assert process is step.process and process.poll() is None
        end(process)
        assert process.poll() is not None

    def test_a_log_is_written_as_it_is(self, monkeypatch):
        """A runner's cp1252 console refuses npm's arrows and check marks."""
        raw = io.BytesIO()
        monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
        bc.show("✔ 日本\n".encode("utf-8") + b"\xff")
        assert raw.getvalue() == "✔ 日本\n".encode("utf-8") + b"\xff"


def _mac_main(monkeypatch, argv=(), broken=None):
    """macos/build_app.py's main() with every step recorded instead of run."""
    calls = []

    def does(name, result=None):
        def call(*args):
            if name == broken:
                sys.exit(f"{name} failed")
            calls.append((name, *args))
            return result
        return call

    names = {name: does(name) for name in (
        "python_deps", "fetch_ffmpeg", "pyinstaller", "finish_api", "bundle_runtime",
        "embed_sparkle", "finish_bundle", "notarize", "write_provenance", "sparkle_plist", "step")}
    names.update(
        argparse=argparse, os=os, sys=sys, ThreadPoolExecutor=ThreadPoolExecutor,
        BUILD="build", APP="app", ARCH="arm64", release_source=lambda: None,
        node_runtime=does("node_runtime", "node-dir"), fetch_sparkle=does("fetch_sparkle", "sparkle-dir"),
        start_api=does("start_api", "server"), make_zip=does("make_zip", "the.zip"),
        bridge_bundle=SimpleNamespace(require_go=does("require_go"), start=does("start_bridge", "bridge"),
                                      finish=does("finish_bridge")))
    monkeypatch.setattr(sys, "argv", ["build_app.py", *argv])
    main = load_build_function("macos/build_app.py", "main", names)
    return main, calls


class TestTheMacBuild:
    def test_the_server_is_built_beside_pyinstaller_and_collected_before_it_is_bundled(self, monkeypatch):
        main, calls = _mac_main(monkeypatch)
        main()
        order = [call[0] for call in calls]
        for first, then in (
                ("python_deps", "start_api"),       # setup_api.py runs on .pydeps
                ("node_runtime", "start_api"),
                ("fetch_ffmpeg", "pyinstaller"),    # collected from macos/lib
                ("start_api", "pyinstaller"),
                ("pyinstaller", "finish_api"),
                ("pyinstaller", "finish_bridge"),   # PyInstaller starts by deleting the app
                ("finish_api", "bundle_runtime"),
                ("embed_sparkle", "finish_bundle")):
            assert order.index(first) < order.index(then), (first, then, order)
        assert ("start_api", "node-dir") in calls and ("finish_api", "server") in calls
        assert ("embed_sparkle", "sparkle-dir") in calls

    def test_no_api_starts_and_waits_for_nothing(self, monkeypatch):
        main, calls = _mac_main(monkeypatch, ["--no-api", "--no-bridge"])
        main()
        assert not {"start_api", "finish_api", "start_bridge", "finish_bridge"} & {c[0] for c in calls}

    @pytest.mark.parametrize("download", ["node_runtime", "fetch_ffmpeg", "fetch_sparkle"])
    def test_a_download_that_fails_stops_the_build(self, monkeypatch, download):
        """A checksum that does not match is a sys.exit, in another thread."""
        main, calls = _mac_main(monkeypatch, broken=download)
        with pytest.raises(SystemExit, match=f"{download} failed"):
            main()
        assert "finish_bundle" not in [call[0] for call in calls]

    @pytest.mark.parametrize("argv, level", [(["--zip"], None), (["--zip", "--zip-level", "1"], 1)])
    def test_only_a_build_that_asks_compresses_less(self, monkeypatch, argv, level):
        main, calls = _mac_main(monkeypatch, argv)
        main()
        assert ("make_zip", level) in calls

    @pytest.mark.parametrize("level, extra", [(None, []), (1, ["--zlibCompressionLevel", "1"])])
    def test_the_zip_command(self, tmp_path, level, extra):
        ran = []
        make_zip = load_build_function("macos/build_app.py", "make_zip", {
            "os": os, "DIST": str(tmp_path), "ROOT": str(tmp_path), "ARCH": "arm64", "APP": "app",
            "step": lambda *_: None, "run": ran.append})
        out = make_zip(level)
        assert ran == [["ditto", "-c", "-k", "--sequesterRsrc", *extra, "--keepParent", "app", out]]

    def test_a_server_build_without_dist_stops(self, tmp_path):
        finish_api = load_build_function("macos/build_app.py", "finish_api", {
            "os": os, "sys": sys, "CLIENT": str(tmp_path), "step": lambda *_: None})
        with pytest.raises(SystemExit, match="did not produce client/api/dist"):
            finish_api(SimpleNamespace(finish=lambda name: None))
        (tmp_path / "api" / "dist").mkdir(parents=True)
        finish_api(SimpleNamespace(finish=lambda name: None))


    def test_a_failed_pip_does_not_wait_for_the_downloads_still_queued(self, monkeypatch):
        main, calls = _mac_main(monkeypatch, broken="python_deps")
        gate = threading.Event()
        main.__globals__["node_runtime"] = lambda: gate.wait(30)
        with pytest.raises(SystemExit, match="python_deps failed"):
            main()
        gate.set()
        for thread in threading.enumerate():
            if thread.name.startswith("downloads"):
                thread.join(30)
        assert not {"fetch_ffmpeg", "fetch_sparkle"} & {call[0] for call in calls}


class TestTheWindowsBuild:
    @staticmethod
    def _onedir(broken=None):
        calls = []

        def does(name, result=None):
            def call(*args):
                if name == broken:
                    raise OSError(f"{name} failed")
                calls.append((name, *args))
                return result
            return call

        names = {name: does(name) for name in (
            "check_tools", "pyinstaller_compile", "freeze_neonize_bridge", "assemble_staging",
            "compile_uninstaller", "create_payload_zip", "compile_installer_stub",
            "append_zip_to_stub", "create_portable_zip")}
        names.update(start_neonize_bridge=does("start_neonize_bridge", "freezing"),
                     ThreadPoolExecutor=ThreadPoolExecutor)
        return load_build_function("build.py", "build_onedir", names), calls

    def test_the_bridge_is_collected_before_anything_is_staged(self):
        build, calls = self._onedir()
        build()
        order = [call[0] for call in calls]
        assert order[:6] == ["check_tools", "start_neonize_bridge", "pyinstaller_compile",
                             "freeze_neonize_bridge", "assemble_staging", "compile_uninstaller"]
        assert ("freeze_neonize_bridge", "freezing") in calls
        assert order.index("create_payload_zip") < order.index("append_zip_to_stub")
        assert "create_portable_zip" in order[6:]

    @pytest.mark.parametrize("step", ["create_portable_zip", "create_payload_zip"])
    def test_a_zip_that_fails_fails_the_build(self, step):
        build, _ = self._onedir(broken=step)
        with pytest.raises(OSError, match=f"{step} failed"):
            build()

    @staticmethod
    def _start_bridge(monkeypatch, tmp_path, ci, skip=False):
        started = []
        monkeypatch.setattr(bc, "BackgroundCommand",
                            lambda command, log, **kw: started.append((command, log, kw)) or "freezing")
        if ci:
            monkeypatch.setenv("CI", "true")
        else:
            monkeypatch.delenv("CI", raising=False)
        start = load_build_function("build.py", "start_neonize_bridge", {
            "args": SimpleNamespace(skip_bridge=skip), "os": os, "PYTHON_CMD": "py",
            "ROOT_DIR": "root", "BUILD_DIR": str(tmp_path), "BRIDGE_OUTDIR": "out"})
        return start(), started

    def test_ci_freezes_the_bridge_beside_the_client(self, monkeypatch, tmp_path):
        result, [(command, _log, kw)] = self._start_bridge(monkeypatch, tmp_path, ci=True)
        assert result == "freezing"
        assert command == ["py", "-u", "-m", "winzapp_tools.bridge_build", "root", "out"]
        assert kw["env"]["PYINSTALLER_CONFIG_DIR"].startswith(str(tmp_path))

    @pytest.mark.parametrize("ci, skip", [(False, False), (True, True)])
    def test_a_local_build_and_one_without_the_bridge_start_nothing(self, monkeypatch, tmp_path, ci, skip):
        assert self._start_bridge(monkeypatch, tmp_path, ci, skip) == (None, [])

    def test_a_bridge_already_on_its_way_is_waited_for_and_not_built_again(self, monkeypatch):
        monkeypatch.setattr(bridge_build, "build", lambda *a, **kw: pytest.fail("built twice"))
        waited = []
        freeze = load_build_function("build.py", "freeze_neonize_bridge", {
            "args": SimpleNamespace(skip_bridge=False), "step": lambda *_: None})
        freeze(SimpleNamespace(finish=waited.append))
        assert len(waited) == 1

    def test_the_child_builds_where_it_is_told(self, monkeypatch, tmp_path):
        built = []
        monkeypatch.setattr(bridge_build, "build", lambda root, out, log: built.append((root, out)))
        bridge_build.main([str(tmp_path / "root"), str(tmp_path / "out")])
        assert built == [(tmp_path / "root", tmp_path / "out")]


class TestTheLinuxTarball:
    #: pigz's part of the pipe, for a machine without it.
    PIGZ = ("import gzip, shutil, sys; f = gzip.open(sys.stdout.buffer, 'wb'); "
            "shutil.copyfileobj(sys.stdin.buffer, f); f.close()")

    @staticmethod
    def _make(tmp_path, pigz, code=""):
        app = tmp_path / "app"
        (app / "lib").mkdir(parents=True)
        (app / "lib" / "x.so").write_bytes(b"x" * 300_000)
        popen = lambda command, **kw: subprocess.Popen([sys.executable, "-c", code], **kw)  # noqa: E731
        make = load_build_function("linux/build_app.py", "make_tarball", {
            "os": os, "sys": sys, "tarfile": tarfile, "DIST": str(tmp_path), "ARCH": "x86_64",
            "APP_DIR": str(app), "step": lambda *_: None,
            "shutil": SimpleNamespace(which=lambda name: pigz),
            "subprocess": SimpleNamespace(Popen=popen, PIPE=subprocess.PIPE)})
        return make()

    @pytest.mark.parametrize("pigz", [None, "/usr/bin/pigz"])
    def test_it_is_the_same_tar_gz_with_or_without_pigz(self, tmp_path, pigz):
        out = self._make(tmp_path, pigz, self.PIGZ)
        with tarfile.open(out, "r:gz") as tf:
            assert tf.extractfile("WinZapp/lib/x.so").read() == b"x" * 300_000

    def test_a_pigz_that_fails_stops_the_build(self, tmp_path):
        with pytest.raises(SystemExit, match="pigz failed"):
            self._make(tmp_path, "/usr/bin/pigz", "import sys; sys.stdin.buffer.read(); sys.exit(1)")
