"""Whether a pull request can change the result of the WPPConnect Server's Jest
suite (ci.yml, job `wppconnect-jest`), from the paths it changes.

    git diff --name-only --no-renames HEAD^1 HEAD | python wpp_tests_needed.py

prints `run=true` or `run=false` for $GITHUB_OUTPUT. The suite tests what
setup_api.py puts together, so it depends on the patches (the tests are among
them), the pinned versions, and setup_api.py with every module it imports.
Those modules are read from the source each time and not listed here: a new
import is covered without anyone remembering this file. In doubt the suite runs:
no changed path at all is an answer nobody expected, not a reason to skip.
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

#: A folder ends in "/". The rest are exact files.
WATCHED = (
    "client/api_patches/",
    "client/wpp_minimum_version.txt",
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    ".gitattributes",
    ".github/workflows/ci.yml",
    ".github/scripts/wpp_tests_needed.py",
)


def _imported_names(source: str):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            yield from (f"{node.module}.{alias.name}" for alias in node.names)


def setup_modules(root: Path = ROOT, entry: str = "setup_api.py") -> set:
    """setup_api.py and every module of this repository it reaches, imports
    inside functions included. It imports from the root and from client/."""
    found, pending = set(), [entry]
    while pending:
        path = pending.pop()
        if path in found:
            continue
        found.add(path)
        for name in _imported_names((root / path).read_text(encoding="utf-8")):
            parts = name.split(".")
            for size in range(1, len(parts) + 1):
                stem = "/".join(parts[:size])
                pending += [candidate for base in ("", "client/")
                            for candidate in (f"{base}{stem}.py", f"{base}{stem}/__init__.py")
                            if (root / candidate).is_file()]
    return found


def needed(changed, modules) -> bool:
    paths = [path.strip() for path in changed if path.strip()]
    return not paths or any(
        path in modules or path in WATCHED
        or any(path.startswith(folder) for folder in WATCHED if folder.endswith("/"))
        for path in paths)


if __name__ == "__main__":
    print("run=" + str(needed(sys.stdin, setup_modules())).lower())
