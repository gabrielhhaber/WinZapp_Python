"""WinZapp's own Python files under client/, for the tests that scan them.

`Path.rglob` walks into every folder before the caller can filter: on a
developer's machine that is client/api's node_modules and client/venv, minutes
of work for files no test wants. This walk never enters them.
"""
import os
from pathlib import Path

CLIENT = Path(__file__).resolve().parents[1] / "client"

#: Folders that are not WinZapp's code (vendored, installed or generated).
NOT_OURS = frozenset({"api", "api2", "node", "lib", "venv", ".venv", "data", "__pycache__"})


def client_sources(root=CLIENT):
    """The .py files under `root`, in a stable order, third-party folders skipped."""
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in NOT_OURS)
        for name in sorted(files):
            if name.endswith(".py"):
                yield Path(folder) / name
