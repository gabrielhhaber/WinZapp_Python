"""Compiled Python files must not be tracked by Git.

Python rewrites them on every run, so a tracked one shows as modified and
makes ``git pull`` refuse to merge. ``.gitignore`` does not help once a file
is tracked, and they have been committed by mistake more than once.
"""

import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_no_compiled_python_file_is_tracked():
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a Git checkout")
    tracked = subprocess.run(
        ["git", "ls-files", "--", "*.pyc", "*.pyo"],
        cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    assert tracked == [], (
        f"{len(tracked)} compiled files are tracked, for example {tracked[:3]}. "
        "Untrack them with: git rm -r --cached -- '*.pyc' '*.pyo'")
