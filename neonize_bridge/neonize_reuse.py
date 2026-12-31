"""Whether `neonize_build/dist/` already holds the package this checkout would build.

Compiling neonize takes over a minute and gives the same library until a patch, a
pin or a tool changes, which 12 of December 2026's 337 merges did. So the builds of
the apps on CI keep the package `main` compiled in a cache named after inputs(), and
`build_neonize.py all` installs that one instead of making it again. A stable
release still compiles its own (docs/traps/release-integrity.md).

inputs() holds everything that decides the package, so there is no "close enough".
Two things no answer gives exactly: the packages mypy-protobuf itself needs, which no
pin names (it only writes type stubs), and on Windows the C runtimes linked into the
DLLs. Microsoft's is part of GitHub's image, which inputs() holds. MinGW's comes with
the setup-msys2 pinned in build-windows.yml: a new pin with the same gcc reaches the
library with the next image.
"""
import hashlib
import json
import os
import platform
import subprocess

import neonize_platform as platforms
import neonize_upstream as upstream

HERE = os.path.dirname(os.path.abspath(__file__))
#: Beside the package, holding its inputs(). Only a whole build of the committed
#: patches has one: the workflows keep a package in the cache when this file is there.
RECORD = "INPUTS.sha256"
#: The code that builds it (build_neteq.py and the sources are in the identity).
SCRIPTS = ("build_neonize.py", "neonize_platform.py", "neonize_upstream.py", upstream.MANIFEST)
#: What Go and the C compiler read from the environment.
SETTINGS = ("CGO_CFLAGS", "CGO_LDFLAGS", "GOAMD64", "GOEXPERIMENT", "GOFLAGS",
            "MACOSX_DEPLOYMENT_TARGET")


def _answer(*command) -> str:
    """The first line a tool answers with: its version."""
    return subprocess.run(command, check=True, capture_output=True,
                          text=True).stdout.strip().split("\n")[0]


def _system() -> str:
    """What the library takes from the system that builds it: the macOS it is compiled
    on, the C library it is linked with, on Windows the image (none on a developer's PC)."""
    return (platform.mac_ver()[0].split(".")[0] or " ".join(platform.libc_ver()).strip()
            or os.environ.get("ImageVersion", ""))


def _read(*path) -> bytes:
    with open(os.path.join(*path), "rb") as f:
        return f.read()


def inputs(target, *, ask=_answer, environ=os.environ, system=_system) -> str:
    """One SHA-256 for everything that decides the package."""
    made_of = {
        "sources": upstream.checkout_identity(HERE),
        "scripts": [upstream.sha256_hex(_read(HERE, name).replace(b"\r\n", b"\n"))
                    for name in SCRIPTS],
        "target": list(target),
        "go": ask("go", "env", "GOVERSION"),
        "compiler": ask(environ.get("CC") or platforms.default_compiler(target), "--version"),
        "system": system(),
        "settings": [environ.get(name, "") for name in SETTINGS],
    }
    return hashlib.sha256(json.dumps(made_of, sort_keys=True).encode()).hexdigest()


def record(dist, target) -> None:
    """Says what the package just built in *dist* is made of."""
    with open(os.path.join(dist, RECORD), "w", encoding="ascii") as f:
        f.write(inputs(target))


def already_built(dist, target) -> bool:
    """Whether *dist* holds the package this checkout and this machine would make,
    whole: every file as SHA256SUMS.txt has it."""
    try:
        made_of = _read(dist, RECORD).decode("ascii")
        sums = _read(dist, "SHA256SUMS.txt").decode("utf-8").splitlines()
        return bool(sums) and made_of == inputs(target) and all(
            upstream.sha256_hex(_read(dist, name)) == digest
            for digest, name in (line.split(" *", 1) for line in sums))
    except (OSError, ValueError):
        return False
