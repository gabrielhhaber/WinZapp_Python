"""How the Mac and Linux builds install the app's packages (winzapp_tools/app_packages.py)."""

import ast
import sys
from pathlib import Path

import pytest

from winzapp_tools import app_packages

ROOT = Path(__file__).resolve().parents[1]


def test_uv_installs_for_the_python_that_builds():
    """Left to itself it would look for another one, of another version or processor."""
    assert app_packages.installer(lambda name: f"/bin/{name}") == [
        "uv", "pip", "install", "--python", sys.executable]


def test_a_machine_without_uv_uses_pip():
    assert app_packages.installer(lambda name: None) == [sys.executable, "-m", "pip", "install"]


@pytest.mark.parametrize("script", ["macos/build_app.py", "linux/build_app.py"])
def test_a_build_repeats_no_option_the_installer_has(script):
    """uv takes an option given twice for a mistake, pip does not mind: only a build
    with uv would stop, and one of them only when PyAudio has to be compiled again."""
    commands = [node.elts for node in ast.walk(ast.parse((ROOT / script).read_text(encoding="utf-8")))
                if isinstance(node, ast.List)]
    installs = [(command[0], given) for command in commands
                if "--target" in (given := [item.value for item in command if isinstance(item, ast.Constant)])]
    assert installs
    for first, given in installs:
        assert isinstance(first, ast.Starred), "not app_packages.installer()"
        options = [word for word in app_packages.installer(lambda name: name) + given if word.startswith("-")]
        assert len(options) == len(set(options)), options
