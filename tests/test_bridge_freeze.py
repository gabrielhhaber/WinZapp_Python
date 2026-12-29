"""winzapp_tools/bridge_freeze.py: the Mac and Linux bundles' shared freezing.
Nothing is frozen: the freezer and the processes are faked."""

import os
import shutil
import sys
from pathlib import Path

import pytest

from winzapp_tools import bridge_freeze as bf


def _bundle(script="/repo/linux/bridge_bundle.py"):
    return bf.BridgeBundle(library_name=lambda arch: f"neonize-{arch}.so",
                           bundled_dir=lambda app: os.path.join(app, bf.FOLDER),
                           go_hint="get Go", script=script)


class _Freezer:
    def __init__(self, library=True):
        self.library = library

    def build(self, root, out, base_python, log):
        frozen = Path(out) / "dist" / bf.FOLDER
        (frozen / "_internal" / "neonize").mkdir(parents=True)
        (frozen / bf.EXECUTABLE).write_text("#!")
        (frozen / bf.EXECUTABLE).chmod(0o755)
        if self.library:
            (frozen / "_internal" / "neonize" / "neonize-amd64.so").write_text("")
        return frozen

    def stage(self, frozen, staging):
        shutil.copytree(frozen, Path(staging) / bf.FOLDER)
        return 2


class _Process:
    pid = 7

    def __init__(self, code=0, running=False):
        self.code, self.running = code, running

    def wait(self, timeout=None):
        self.running = False
        return self.code

    def poll(self):
        return None if self.running else self.code


@pytest.mark.skipif(sys.platform == "win32", reason="execute bits")
def test_a_frozen_bridge_is_staged_into_the_app(tmp_path):
    bridge = _bundle().bundle(str(tmp_path), str(tmp_path / "app"), str(tmp_path / "build"),
                              "amd64", log=lambda *_: None, which=lambda _: "go",
                              freezer=_Freezer())
    assert bridge == str(tmp_path / "app" / bf.FOLDER)


def test_a_bridge_without_its_library_stops_the_build(tmp_path):
    with pytest.raises(SystemExit, match="neonize-amd64.so is missing"):
        _bundle().bundle(str(tmp_path), str(tmp_path / "app"), str(tmp_path / "build"),
                         "amd64", log=lambda *_: None, which=lambda _: "go",
                         freezer=_Freezer(library=False))


def test_without_go_the_build_stops_and_says_how_to_go_on():
    with pytest.raises(SystemExit, match="get Go.*--no-bridge"):
        _bundle().require_go(which=lambda _: None)


def test_the_freeze_runs_the_platform_script_in_its_own_session(tmp_path):
    started, registered = {}, []

    def popen(command, stdout, stderr, env, start_new_session):
        started.update(command=command, env=env, session=start_new_session)
        return _Process()

    script = str(tmp_path / "bridge_bundle.py")
    freezing = _bundle(script).start(str(tmp_path / "build"), python="/py", popen=popen,
                                     at_exit=lambda *call: registered.append(call))
    assert started["command"] == ["/py", script, "freeze", str(tmp_path / "build")]
    assert started["session"] is True
    assert started["env"]["PYINSTALLER_CONFIG_DIR"] == str(tmp_path / "build" / "bridge-pyinstaller")
    assert registered == [(bf.stop, freezing.process)]


def test_a_failed_freeze_stops_the_build_and_shows_its_output(tmp_path):
    log_path = tmp_path / "bridge.log"
    log_path.write_text("go: build failed")
    shown = []
    with pytest.raises(SystemExit, match="exit 2"):
        _bundle().finish(bf.Freezing(_Process(code=2), str(log_path), "none"),
                         str(tmp_path), "amd64", log=shown.append)
    assert shown == ["go: build failed"]


def test_stop_ends_only_a_freeze_still_running():
    signals = []
    for process in (_Process(running=True), _Process()):
        bf.stop(process, killpg=lambda pid, sig: signals.append(sig))
    assert signals == [bf.signal.SIGTERM]
