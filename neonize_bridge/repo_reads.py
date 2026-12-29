"""The files of this repository the bridge's tests open outside their folder.

ci.yml runs this suite only for a pull request that touches something it
depends on (.github/scripts/suites_needed.py). A test that starts reading another
file of the repository would make that rule wrong without anybody noticing, so
conftest.py fails it until the rule covers the file.

Test tooling, never imported by the bridge.
"""
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDER = "neonize_bridge/"
_COMPILED = re.compile(r"__pycache__/([^/]+?)\.[^/]*\.pyc$")
_opened = set()


def repository_path(path):
    """*path* relative to the repository, a compiled module as its source; None
    for anything else and for the bridge's own files."""
    if not isinstance(path, (str, os.PathLike)):
        return None                 # a descriptor
    absolute = os.path.normcase(os.path.abspath(path))
    root = os.path.normcase(str(ROOT)) + os.sep
    if not absolute.startswith(root):
        return None
    relative = os.path.abspath(path)[len(root):].replace("\\", "/")
    if relative.startswith(FOLDER):
        return None
    return _COMPILED.sub(r"\1.py", relative)


def _hook(event, arguments):
    if event == "open":
        path = repository_path(arguments[0])
        if path is not None:
            _opened.add(path)


def watch():
    """From here to the end of the process; an audit hook cannot be removed."""
    sys.addaudithook(_hook)


def take():
    """What was opened since the last call."""
    taken = set(_opened)
    _opened.clear()
    return taken


def _tracked(path):
    """Installed packages, reports and caches are not the repository's."""
    try:
        run = subprocess.run(["git", "ls-files", "--", path], cwd=ROOT, capture_output=True,
                             text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return True                 # no git to ask: better to complain
    return bool(run.stdout.strip())


class Rule:
    """What makes CI run this suite, from the script CI itself asks."""

    def __init__(self):
        spec = importlib.util.spec_from_file_location(
            "suites_needed", ROOT / ".github" / "scripts" / "suites_needed.py")
        self._script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self._script)
        self._suite = self._script.SUITES["neonize"]
        self._reached = self._script.modules(self._suite)
        self._known = set()

    def uncovered(self, paths):
        """The repository's files among *paths* whose change would not run the
        suite."""
        found = sorted(path for path in set(paths) - self._known
                       if not self._script.needed([path], self._suite, self._reached)
                       and _tracked(path))
        self._known |= set(paths) - set(found)
        return found
