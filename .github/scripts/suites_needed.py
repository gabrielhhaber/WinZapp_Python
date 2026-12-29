"""Which of ci.yml's two suites with a build of their own a pull request can
change the result of, from the paths it changes.

    git diff --name-only --no-renames HEAD^1 HEAD | python suites_needed.py

prints `wppconnect=true` or `false` and `neonize=true` or `false` for
$GITHUB_OUTPUT: the WPPConnect Server's Jest suite (job `wppconnect-jest`) and
the Neonize bridge's build and tests (job `neonize-bridge`).

A suite depends on the folders and files it watches, plus every module of this
repository its Python reaches. Those modules are read from the source each time
and not listed here: a new import is covered without anyone remembering this
file. What the bridge's tests open without importing it is listed, and
neonize_bridge/conftest.py fails a test that opens a file neither covers.

In doubt a suite runs: no changed path at all is an answer nobody expected, not
a reason to skip.
"""
import ast
import sys
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]

#: What decides how any suite is run.
ALWAYS = (
    ".python-version",
    ".gitattributes",
    ".github/workflows/ci.yml",
    ".github/scripts/suites_needed.py",
)


class Suite(NamedTuple):
    #: A folder ends in "/". The rest are exact files.
    watched: tuple
    #: Where the search for imported modules starts: files, or patterns.
    entries: tuple


SUITES = {
    # What setup_api.py puts together: the patches (the tests are among them),
    # the pinned versions, and setup_api.py itself.
    "wppconnect": Suite(
        watched=("client/api_patches/", "client/wpp_minimum_version.txt",
                 "pyproject.toml", "uv.lock"),
        entries=("setup_api.py",)),
    # The whole bridge folder (code, tests, patches, pins, locks, documents) and
    # the Rust and Go sources its build compiles; the client modules its tests
    # check the two ends of a contract with; the ffmpeg they convert with.
    "neonize": Suite(
        watched=("neonize_bridge/", "native/", "requirements-dev.txt",
                 "client/lib/ffmpeg.exe"),
        # reply_failure.py is loaded by its path (test_responses.py), so no import
        # names it.
        entries=("neonize_bridge/*.py", "client/core/reply_failure.py")),
}


def _imported_names(source: str, package: list):
    """The dotted names *source* imports; a relative one as seen from the root,
    *package* being its folder."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            above = package[:len(package) - node.level + 1] if node.level else []
            module = ".".join(above + ([node.module] if node.module else []))
            if module:
                yield module
            yield from (f"{module}.{alias.name}".lstrip(".") for alias in node.names)


def reached(suite: Suite, root: Path = ROOT) -> set:
    """The suite's entries and every module of this repository they reach,
    imports inside functions included. They import from the root, from client/
    and from their own folder.

    Every place an import could be found in is part of the answer, whether or not
    a file is there: a pull request that deletes or renames a module leaves its
    old path in the list of changes and no file to read."""
    found = set()
    named = set(suite.entries)
    pending = [path.relative_to(root).as_posix()
               for entry in suite.entries for path in root.glob(entry)]
    while pending:
        path = pending.pop()
        if path in found:
            continue
        found.add(path)
        own = path.rpartition("/")[0]
        bases = {"", "client/", own + "/" if own else ""}
        for name in _imported_names((root / path).read_text(encoding="utf-8"),
                                    own.split("/") if own else []):
            parts = name.split(".")
            for size in range(1, len(parts) + 1):
                stem = "/".join(parts[:size])
                candidates = {f"{base}{stem}{end}" for base in bases
                              for end in (".py", "/__init__.py")}
                pending += [path for path in candidates - named if (root / path).is_file()]
                named |= candidates
    return found | named


def modules(suite: Suite, root: Path = ROOT) -> set:
    """Those of reached() that exist."""
    return {path for path in reached(suite, root) if (root / path).is_file()}


def needed(changed, suite: Suite, imported: set) -> bool:
    """*imported*: what reached() answered for the suite."""
    paths = [path.strip() for path in changed if path.strip()]
    watched = ALWAYS + suite.watched
    return not paths or any(
        path in imported or path in watched
        or any(path.startswith(folder) for folder in watched if folder.endswith("/"))
        for path in paths)


if __name__ == "__main__":
    lines = list(sys.stdin)
    for name, suite in SUITES.items():
        print(f"{name}={str(needed(lines, suite, reached(suite))).lower()}")
