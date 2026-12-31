"""What an Intel build on an Apple Silicon Mac runs as the machine's own processes
(winzapp_tools/rosetta.py). macos/tests/test_intel_on_apple_silicon.py runs it there."""

import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from winzapp_tools import rosetta

FREEZE = ["python", "-m", "PyInstaller", "--name", "x", "server.py"]


def _machine(monkeypatch, system="darwin", process="x86_64"):
    monkeypatch.setattr(rosetta, "sys", SimpleNamespace(platform=system))
    monkeypatch.setattr(rosetta, "platform", SimpleNamespace(machine=lambda: process))


@pytest.mark.parametrize("machine, sysctl, translated", [
    ({}, "1\n", True),
    ({}, "0\n", False),                                     # an Intel Mac that knows the name
    ({}, "", False),                                        # one that does not: an error, nothing said
    ({"process": "arm64"}, None, False),
    ({"system": "linux"}, None, False),
    ({"system": "win32", "process": "AMD64"}, None, False),
])
def test_what_is_an_intel_process_on_apple_silicon(monkeypatch, machine, sysctl, translated):
    _machine(monkeypatch, **machine)

    def run(command, **kw):
        assert sysctl is not None, "asked a machine that cannot be one"
        return SimpleNamespace(stdout=sysctl)
    assert rosetta.translated(run) is translated


@pytest.mark.parametrize("translated, python", [
    (False, "macosx-10.15-universal2"),
    (True, "macosx-10.15-x86_64"),              # a Python with no other half
])
def test_everywhere_else_a_command_stays_as_it_is(monkeypatch, translated, python):
    monkeypatch.setattr(rosetta, "translated", lambda: translated)
    monkeypatch.setattr(rosetta, "sysconfig", SimpleNamespace(get_platform=lambda: python))
    assert rosetta.native(["python", "x.py"]) == ["python", "x.py"]
    assert rosetta.pyinstaller(FREEZE) == FREEZE


def test_there_it_is_asked_for_the_other_half(monkeypatch):
    monkeypatch.setattr(rosetta, "python_can_be_native", lambda: True)
    assert rosetta.native(["python", "x.py"]) == ["/usr/bin/arch", "-arm64", "python", "x.py"]
    assert rosetta.pyinstaller(FREEZE) == ["/usr/bin/arch", "-arm64", "python", "-c", rosetta.PYINSTALLER,
                                           "--name", "x", "server.py"]


def test_pyinstaller_gets_its_arguments_and_takes_the_mac_for_an_intel_one(tmp_path):
    package = tmp_path / "PyInstaller"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "__main__.py").write_text(
        "import platform, sys\ndef run():\n    print(platform.machine(), *sys.argv[1:])\n")
    said = subprocess.run([sys.executable, "-c", rosetta.PYINSTALLER, *FREEZE[3:]], check=True,
                          capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=str(tmp_path)))
    assert said.stdout.split() == ["x86_64", "--name", "x", "server.py"]


def test_a_package_that_does_not_load_leaves_the_next_to_load(tmp_path):
    (tmp_path / "broken.py").write_text("raise OSError('no such library')")
    (tmp_path / "whole.py").write_text("print('whole loaded')")
    said = subprocess.run([sys.executable, "-c", rosetta.LOAD, "broken", "missing", "whole"], check=True,
                          capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=str(tmp_path)))
    broken, missing, whole = said.stdout.splitlines()
    assert "no such library" in broken and "missing" in missing and whole == "whole loaded"
