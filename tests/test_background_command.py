"""Build steps that run beside the others: the child process itself, and who
waits for whom in each build script. Nothing is built: the scripts' functions
are loaded by AST (importing build.py downloads native assets)."""

import argparse
import ast
import hashlib
import io
import os
import signal
import subprocess
import sys
import tarfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from tests.test_gettext_build import ROOT, load_build_function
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

    def test_what_it_started_ends_with_it(self):
        """The Go build and PyInstaller of the bridge's freeze share its session.
        A command that already ended is left alone."""
        signals = []
        running = SimpleNamespace(pid=7, poll=lambda: None, wait=lambda timeout: 0)
        ended = SimpleNamespace(pid=8, poll=lambda: 0)
        for process in (running, ended):
            bc.stop(process, killpg=lambda pid, sig: signals.append((pid, sig)))
        assert signals == [(7, signal.SIGTERM)]

    def test_a_log_is_written_as_it_is(self, monkeypatch):
        """A runner's cp1252 console refuses npm's arrows and check marks."""
        raw = io.BytesIO()
        monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
        bc.show("✔ 日本\n".encode("utf-8") + b"\xff")
        assert raw.getvalue() == "✔ 日本\n".encode("utf-8") + b"\xff"


def _pinned(ci):
    """build_env, for a build on CI or not."""
    return SimpleNamespace(builds_the_pinned_server=lambda: ci)


def _mac_main(monkeypatch, argv=(), broken=None, ci=True, app="app", translated=False):
    """macos/build_app.py's main() with every step recorded instead of run."""
    calls = []

    def does(name, result=None):
        def call(*args, **options):
            if name == broken:
                sys.exit(f"{name} failed")
            calls.append((name, *args, *options.items()))
            return result
        return call

    names = {name: does(name) for name in (
        "python_deps", "translate_ahead", "fetch_ffmpeg", "pyinstaller", "bundle_runtime",
        "embed_sparkle", "finish_bundle", "notarize", "write_provenance", "sparkle_plist", "step", "install")}
    names.update(
        argparse=argparse, os=os, sys=sys, ThreadPoolExecutor=ThreadPoolExecutor,
        BUILD="build", APP=app, ARCH="arm64", release_source=lambda: None, build_env=_pinned(ci),
        rosetta=SimpleNamespace(translated=lambda: translated), fetch_sparkle=does("fetch_sparkle", "sparkle-dir"),
        node_runtime=lambda *arch: does("node_runtime", "-".join(("node", *arch, "dir")))(*arch),
        start_server=does("start_server", "server"), make_zip=does("make_zip", "the.zip"),
        bridge_bundle=SimpleNamespace(require_go=does("require_go"), start=does("start_bridge", "bridge"),
                                      finish=does("finish_bridge")))
    monkeypatch.setattr(sys, "argv", ["build_app.py", *argv])
    main = load_build_function("macos/build_app.py", "main", names)
    return main, calls


class TestTheMacBuild:
    @pytest.mark.parametrize("ci", [True, False])
    def test_the_server_is_built_beside_the_app_and_bundled_into_it(self, monkeypatch, ci):
        main, calls = _mac_main(monkeypatch, ci=ci)
        main()
        order = [call[0] for call in calls]
        for first, then in (
                ("node_runtime", "start_server"),
                ("python_deps", "translate_ahead"),
                ("translate_ahead", "pyinstaller"),
                ("fetch_ffmpeg", "pyinstaller"),    # collected from macos/lib
                ("start_server", "pyinstaller"),
                ("pyinstaller", "bundle_runtime"),  # PyInstaller starts by deleting the app
                ("pyinstaller", "finish_bridge"),
                ("embed_sparkle", "finish_bundle")):
            assert order.index(first) < order.index(then), (first, then, order)
        assert ("start_server", "node-dir", None, ("build", True)) in calls
        assert ("bundle_runtime", "server") in calls and ("embed_sparkle", "sparkle-dir") in calls

    def test_an_intel_build_on_apple_silicon_does_the_work_with_a_native_node(self, monkeypatch):
        """Translated, the Intel Node that the app gets broke down in 1 build of 11."""
        main, calls = _mac_main(monkeypatch, translated=True)
        main()
        assert [call for call in calls if call[0] == "node_runtime"] == [("node_runtime",), ("node_runtime", "arm64")]
        assert ("start_server", "node-dir", "node-arm64-dir", ("build", True)) in calls

    def test_ci_does_not_wait_for_the_packages_to_start_the_server(self, monkeypatch):
        main, calls = _mac_main(monkeypatch)
        started = threading.Event()
        names = main.__globals__
        start = names["start_server"]
        names["start_server"] = lambda *args, **options: (start(*args, **options), started.set())[0]
        names["python_deps"] = lambda: started.wait(30) or pytest.fail("the server waited for the packages")
        main()

    def test_a_local_build_asks_which_server_is_approved_which_takes_a_package(self, monkeypatch):
        main, calls = _mac_main(monkeypatch, ci=False)
        main()
        order = [call[0] for call in calls]
        assert order.index("python_deps") < order.index("start_server")

    def test_no_api_takes_the_server_as_it_is(self, monkeypatch):
        main, calls = _mac_main(monkeypatch, ["--no-api", "--no-bridge"])
        main()
        assert ("start_server", "node-dir", None, ("build", False)) in calls
        assert not {"start_bridge", "finish_bridge"} & {c[0] for c in calls}

    @pytest.mark.parametrize("builder, build, extra", [
        (None, True, []), (None, False, ["--no-build"]), ("native", True, ["--build-with", "native"])])
    def test_the_servers_process(self, tmp_path, builder, build, extra):
        started = []
        start = load_build_function("macos/build_app.py", "start_server", {
            "os": os, "sys": sys, "HERE": "macos", "ROOT": "root", "BUILD": "build", "RUNTIME": "runtime",
            "step": lambda *_: None, "env_with_pydeps": lambda: {"PYTHONPATH": ".pydeps"},
            "BackgroundCommand": lambda command, log, **kw: started.append((command, log, kw)) or "server"})
        assert start("node-dir", builder, build=build) == "server"
        assert started == [([sys.executable, "-u", os.path.join("macos", "server_runtime.py"),
                             "node-dir", "runtime", *extra], os.path.join("build", "api.log"),
                            {"env": {"PYTHONPATH": ".pydeps"}, "cwd": "root"})]

    @pytest.mark.parametrize("translated", [True, False])
    def test_rosetta_has_the_largest_libraries_before_pyinstaller_loads_them(self, translated):
        started = []
        translate_ahead = load_build_function("macos/build_app.py", "translate_ahead", {
            "os": os, "sys": sys, "BUILD": "build", "TRANSLATED_AHEAD": (["av"], ["wx", "AppKit"]),
            "rosetta": SimpleNamespace(translated=lambda: translated, LOAD="load"),
            "env_with_pydeps": lambda: {"PYTHONPATH": ".pydeps"},
            "BackgroundCommand": lambda command, log, **kw: started.append((command, log, kw))})
        translate_ahead()
        python = [sys.executable, "-s", "-S", "-c", "load"]     # as PyInstaller's children load them
        assert started == ([
            ([*python, *packages], os.path.join("build", log), {"env": {"PYTHONPATH": ".pydeps"}})
            for packages, log in ((["av"], "translate-av.log"), (["wx", "AppKit"], "translate-wx.log"))
        ] if translated else [])

    def test_the_app_takes_the_finished_runtime(self, tmp_path):
        runtime, app = tmp_path / "runtime", tmp_path / "WinZapp.app"
        (app / "Contents" / "Resources").mkdir(parents=True)
        bundle = load_build_function("macos/build_app.py", "bundle_runtime", {
            "os": os, "step": lambda *_: None, "RUNTIME": str(runtime), "APP": str(app)})

        def finish(name):
            runtime.mkdir()
            (runtime / "STAMP").write_text("stamp")
        bundle(SimpleNamespace(finish=finish))
        assert (app / "Contents" / "Resources" / "runtime" / "STAMP").read_text() == "stamp"
        assert not runtime.exists()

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
        assert ("make_zip", level) in calls and "write_provenance" in [call[0] for call in calls]

    def test_the_last_build_can_be_compressed_by_itself(self, monkeypatch, tmp_path):
        main, calls = _mac_main(monkeypatch, ["--zip-only", "--zip-level", "1"], app=str(tmp_path))
        main()
        assert calls == [("make_zip", 1)]       # without the provenance: it is not for a release

    def test_there_has_to_be_one(self, monkeypatch, tmp_path):
        main, calls = _mac_main(monkeypatch, ["--zip-only"], app=str(tmp_path / "none"))
        with pytest.raises(SystemExit, match="no build in macos/dist"):
            main()
        assert calls == []

    @pytest.mark.parametrize("level, extra", [(None, []), (1, ["--zlibCompressionLevel", "1"])])
    def test_the_zip_command(self, tmp_path, level, extra):
        ran = []
        make_zip = load_build_function("macos/build_app.py", "make_zip", {
            "os": os, "DIST": str(tmp_path), "ROOT": str(tmp_path), "ARCH": "arm64", "APP": "app",
            "step": lambda *_: None, "run": ran.append})
        out = make_zip(level)
        assert ran == [["ditto", "-c", "-k", "--sequesterRsrc", *extra, "--keepParent", "app", out]]

    @staticmethod
    def _build_the_server(tmp_path, code):
        ran = []
        run = lambda command, **kw: ran.append((command, kw)) or SimpleNamespace(returncode=code)  # noqa: E731
        load_build_function("macos/server_runtime.py", "build", {
            "os": os, "sys": sys, "CLIENT": str(tmp_path), "ROOT": "root", "NODE_ARCH": "x64",
            "subprocess": SimpleNamespace(run=run)})("node-dir")
        return ran

    @pytest.mark.parametrize("extra, builder, built", [
        ([], "node-dir", True), (["--no-build"], "node-dir", False), (["--build-with", "native"], "native", True)])
    def test_the_app_gets_its_own_node_whoever_did_the_work(self, extra, builder, built):
        calls = []
        load_build_function("macos/server_runtime.py", "main", {
            "argparse": argparse, "time": time, "build": lambda *args: calls.append(("build", *args)),
            "stage": lambda *args: calls.append(("stage", *args))})(["node-dir", "runtime", *extra])
        assert calls == [("build", builder)] * built + [("stage", "node-dir", "runtime")]

    def test_npm_is_asked_for_the_apps_processor_and_no_chrome(self, tmp_path):
        """The Node that runs it may be of the other, and the app downloads its own Chrome."""
        (tmp_path / "api" / "dist").mkdir(parents=True)
        [(_, options)] = self._build_the_server(tmp_path, 0)
        asked = {"npm_config_os": "darwin", "npm_config_cpu": "x64", "PUPPETEER_SKIP_DOWNLOAD": "1"}
        assert {name: options["env"].get(name) for name in asked} == asked

    @staticmethod
    def _node_runtime(tmp_path, archives, checksums=None):
        """node_runtime() of an Intel build, with *archives* on the site."""
        def download(url, dest=None):
            name = url.rsplit("/", 1)[-1]
            if dest is None:
                listed = checksums or {name: hashlib.sha256(data).hexdigest() for name, data in archives.items()}
                return "".join(f"{digest}  {name}\n" for name, digest in listed.items()).encode()
            with open(dest, "wb") as fh:
                fh.write(archives[name])
        return load_build_function("macos/build_app.py", "node_runtime", {
            "os": os, "sys": sys, "hashlib": hashlib, "tarfile": tarfile, "NODE_ARCH": "x64",
            "NODE_CACHE": str(tmp_path), "node_version": lambda: "1.2.3", "step": lambda *_: None,
            "download": download})

    @staticmethod
    def _node_archive(arch):
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            entry = tarfile.TarInfo(f"node-v1.2.3-darwin-{arch}/bin/node")
            entry.size = len(arch)
            tar.addfile(entry, io.BytesIO(arch.encode()))
        return archive.getvalue()

    def test_the_node_is_the_apps_unless_another_is_asked_for(self, tmp_path):
        node_runtime = self._node_runtime(tmp_path, {
            f"node-v1.2.3-darwin-{arch}.tar.gz": self._node_archive(arch) for arch in ("arm64", "x64")})
        for folder, arch in ((node_runtime(), "x64"), (node_runtime("arm64"), "arm64")):
            assert folder == str(tmp_path / f"node-v1.2.3-darwin-{arch}")
            assert (tmp_path / folder / "bin" / "node").read_text() == arch

    def test_a_node_with_another_checksum_stops_the_build(self, tmp_path):
        name = "node-v1.2.3-darwin-arm64.tar.gz"
        node_runtime = self._node_runtime(tmp_path, {name: self._node_archive("arm64")}, {name: "0" * 64})
        with pytest.raises(SystemExit, match="checksum mismatch"):
            node_runtime("arm64")
        assert not (tmp_path / "node-v1.2.3-darwin-arm64").exists()

    def test_a_server_build_without_dist_stops(self, tmp_path):
        with pytest.raises(SystemExit, match="did not produce client/api/dist"):
            self._build_the_server(tmp_path, 0)
        (tmp_path / "api" / "dist").mkdir(parents=True)
        [(command, options)] = self._build_the_server(tmp_path, 0)
        assert command == [sys.executable, "-u", os.path.join("root", "setup_api.py")]
        assert options["env"]["PATH"].startswith(os.path.join("node-dir", "bin") + os.pathsep)

    def test_a_server_build_that_fails_stops_though_an_older_one_is_there(self, tmp_path):
        (tmp_path / "api" / "dist").mkdir(parents=True)
        with pytest.raises(SystemExit, match=r"setup_api.py failed \(exit 3\)"):
            self._build_the_server(tmp_path, 3)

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


class TestTheLinuxBuild:
    @staticmethod
    def _main(monkeypatch, *argv, ci=True):
        """linux/build_app.py's main() with every step recorded instead of run."""
        calls = []

        def does(name, result=None):
            return lambda *args: calls.append((name, *args)) or result

        server = SimpleNamespace(finish=does("finish_api"))
        names = {name: does(name) for name in (
            "install_deps", "pyinstaller", "bundle_runtime", "make_tarball", "step")}
        names.update(
            argparse=argparse, sys=SimpleNamespace(platform="linux", exit=sys.exit), NODE_ARCH="x64",
            ARCH="x86_64", BUILD="build", APP_DIR="app", build_env=_pinned(ci),
            fetch_node=does("fetch_node", "node-dir"), start_api=does("start_api", server),
            bridge_bundle=SimpleNamespace(require_go=does("require_go"), start=does("start_bridge", "bridge"),
                                          finish=does("finish_bridge")))
        monkeypatch.setattr(sys, "argv", ["build_app.py", *argv])
        load_build_function("linux/build_app.py", "main", names)()
        return calls

    @pytest.mark.parametrize("ci", [True, False])
    def test_the_server_and_the_bridge_are_built_beside_the_app(self, monkeypatch, ci):
        calls = self._main(monkeypatch, "--tarball", ci=ci)
        order = [call[0] for call in calls]
        # Off CI setup_api.py asks which server is approved, which takes a package.
        beside_the_packages = ("start_api", "install_deps") if ci else ("install_deps", "start_api")
        for first, then in (
                ("start_bridge", "fetch_node"),
                ("fetch_node", "start_api"),
                beside_the_packages,
                ("install_deps", "pyinstaller"),
                ("start_api", "pyinstaller"),
                ("pyinstaller", "finish_api"),
                ("finish_api", "bundle_runtime"),
                ("pyinstaller", "bundle_runtime"),  # PyInstaller starts by deleting the bundle
                ("pyinstaller", "finish_bridge"),
                ("finish_bridge", "make_tarball")):
            assert order.index(first) < order.index(then), (first, then, order)
        assert calls.count(("start_api", "node-dir")) == 1

    def test_the_server_is_built_without_a_chrome(self):
        """The app downloads its own on the user's computer."""
        started = []
        load_build_function("linux/build_app.py", "start_api", {
            "os": os, "sys": sys, "ROOT": "root", "BUILD": "build", "step": lambda *_: None,
            "env_with_pydeps": lambda: {"PATH": "path"},
            "BackgroundCommand": lambda command, log, **kw: started.append((command, kw["env"]))})("node-dir")
        assert started == [([sys.executable, "-u", os.path.join("root", "setup_api.py")], {
            "PATH": os.path.join("node-dir", "bin") + os.pathsep + "path", "PUPPETEER_SKIP_DOWNLOAD": "1"})]

    @pytest.mark.parametrize("ci", [True, False])
    def test_what_is_left_out_is_not_waited_for(self, monkeypatch, ci):
        calls = {call[0] for call in self._main(monkeypatch, "--no-api", "--no-bridge", "--no-deps", ci=ci)}
        assert not {"start_api", "finish_api", "start_bridge", "finish_bridge", "install_deps"} & calls
        assert {"pyinstaller", "bundle_runtime"} <= calls


class TestTheWindowsBuild:
    @staticmethod
    def _onedir(broken=None, server=None):
        """build_onedir() with its steps recorded; *server* is on its way already."""
        calls = []

        def does(name, result=None):
            def call(*args):
                if name == broken:
                    raise OSError(f"{name} failed")
                calls.append((name, *args))
                return result
            return call

        names = {name: does(name) for name in (
            "check_tools", "check_server", "pyinstaller_compile", "freeze_neonize_bridge",
            "assemble_staging", "compile_uninstaller", "create_payload_zip",
            "compile_installer_stub", "append_zip_to_stub", "create_portable_zip")}
        names.update(start_server=does("start_server", server),
                     start_neonize_bridge=does("start_neonize_bridge", "freezing"),
                     ThreadPoolExecutor=ThreadPoolExecutor)
        return load_build_function("build.py", "build_onedir", names), calls

    def test_the_server_and_the_bridge_are_collected_before_anything_is_staged(self):
        build, calls = self._onedir(server="building")
        build()
        assert calls[:8] == [
            ("check_tools",), ("start_server",), ("start_neonize_bridge",), ("pyinstaller_compile",),
            ("check_server", "building"), ("freeze_neonize_bridge", "freezing"),
            ("assemble_staging",), ("compile_uninstaller",)]
        order = [call[0] for call in calls]
        assert order.index("create_payload_zip") < order.index("append_zip_to_stub")
        assert "create_portable_zip" in order[8:]

    def test_a_server_that_is_there_is_checked_before_anything_runs_beside_it(self):
        """Checking it can build it again (a patch edited since), which rewrites client/api."""
        build, calls = self._onedir()
        build()
        assert calls[:4] == [("check_tools",), ("start_server",), ("check_server",),
                             ("start_neonize_bridge",)]
        assert [call[0] for call in calls].count("check_server") == 1

    @staticmethod
    def _start_server(monkeypatch, ci, built):
        started = []
        monkeypatch.setattr(bc, "BackgroundCommand",
                            lambda command, log, **kw: started.append((command, log, kw)) or "building")
        start = load_build_function("build.py", "start_server", {
            "os": os, "PYTHON_CMD": "py", "ROOT_DIR": "root", "BUILD_DIR": "build",
            "side_by_side": lambda: ci, "server_is_built": lambda: built})
        return start(), started

    def test_ci_builds_the_server_beside_the_client(self, monkeypatch):
        result, [(command, log, kw)] = self._start_server(monkeypatch, ci=True, built=False)
        assert result == "building"
        assert command == ["py", "-u", os.path.join("root", "setup_api.py")]
        assert (log, kw) == (os.path.join("build", "api.log"), {"cwd": "root"})

    @pytest.mark.parametrize("ci, built", [(False, False), (True, True)])
    def test_a_local_build_and_a_server_that_is_there_start_nothing(self, monkeypatch, ci, built):
        assert self._start_server(monkeypatch, ci, built) == (None, [])

    @staticmethod
    def _check_server(tmp_path, drifted=(), built=True):
        calls = []
        (tmp_path / "api").mkdir()
        check = load_build_function("build.py", "check_server", {
            "os": os, "sys": sys, "API_DIR": str(tmp_path / "api"),
            "_api_patches_out_of_sync": lambda: calls.append("compared") or list(drifted),
            "_resync_api_patches": lambda paths: calls.append(("built again", paths)),
            "server_is_built": lambda: built})
        return check, calls

    def test_the_server_is_compared_with_the_patches_once_it_ended(self, tmp_path):
        check, calls = self._check_server(tmp_path)
        check(SimpleNamespace(finish=lambda name: calls.append("waited")))
        assert calls == ["waited", "compared"]

    def test_a_server_from_other_patches_is_built_again(self, tmp_path):
        check, calls = self._check_server(tmp_path, drifted=["start.js"])
        check()
        assert calls == ["compared", ("built again", ["start.js"])]

    def test_a_build_without_the_server_stops(self, tmp_path, capsys):
        check, _ = self._check_server(tmp_path, built=False)
        with pytest.raises(SystemExit) as stop:
            check()
        assert stop.value.code == 1 and "server.js" in capsys.readouterr().out

    @pytest.mark.parametrize("ci, onefile, first", [
        (False, False, True), (False, True, True), (True, True, True), (True, False, False)])
    def test_only_the_onedir_build_on_ci_starts_without_the_server(self, ci, onefile, first):
        """The onefile one embeds it as PyInstaller runs."""
        ran = []
        load_build_function("build.py", "ensure_build_assets", {
            "os": os, "shutil": SimpleNamespace(which=lambda tool: tool), "ONEFILE": onefile,
            "GCC_CMD": "gcc", "WINDRES_CMD": "windres", "check_static_zlib": lambda: None,
            "portable_node_version": lambda exe: "22", "NODE_DIR": "node", "NODE_VERSION": "22",
            "portable_node_needs_replacing": lambda installed, wanted: False,
            "server_is_built": lambda: False, "side_by_side": lambda: ci,
            "run": ran.append, "PYTHON_CMD": "py", "ROOT_DIR": "root"})()
        assert ran == ([["py", os.path.join("root", "setup_api.py")]] if first else [])

    def test_ffmpeg_is_looked_for_when_it_is_bundled(self):
        """It comes with the server's packages. Asked for as build.py loads, before the
        server is there on CI, the answer would be another ffmpeg and nothing would say so."""
        tree = ast.parse((ROOT / "build.py").read_text(encoding="utf-8"))
        callers = {statement.name if isinstance(statement, ast.FunctionDef) else "the module"
                   for statement in tree.body for node in ast.walk(statement)
                   if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "ffmpeg_exe"}
        assert callers == {"pyinstaller_compile", "assemble_staging"}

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
            "ROOT_DIR": "root", "BUILD_DIR": str(tmp_path), "BRIDGE_OUTDIR": "out",
            "side_by_side": load_build_function("build.py", "side_by_side", {"os": os})})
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
