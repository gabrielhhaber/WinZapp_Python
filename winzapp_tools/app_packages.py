"""How a Mac or Linux build installs the app's Python packages into .pydeps."""

import shutil
import sys


def installer(which=shutil.which) -> list:
    """The command that installs packages, to be followed by pip's arguments.

    uv where there is one: it takes the same arguments and chooses the same versions, in
    a third of pip's time (docs/reference/ci-workflows.md)."""
    if which("uv"):
        return ["uv", "pip", "install", "--python", sys.executable]
    return [sys.executable, "-m", "pip", "install"]
