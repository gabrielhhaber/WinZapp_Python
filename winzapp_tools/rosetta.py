"""An Intel build on an Apple Silicon Mac: what of it need not run as Intel.

The build's Python is then an Intel process that Apple's Rosetta translates, and so is
what it starts, wherever the program has an Intel half. Python itself is two to three
times slower that way: PyInstaller took 188 s for the bridge, and 63 s with only the
children that import its packages Intel. On any other machine these functions change
nothing.
"""

import platform
import subprocess
import sys
import sysconfig

NATIVE = ["/usr/bin/arch", "-arm64"]

#: PyInstaller's program, told that it is on an Intel Mac. It asks to choose the half of
#: each library that the app gets, and what its children run as: those import the app's
#: packages and stay Intel. Its own process reads, compiles, signs and copies files.
PYINSTALLER = ("import platform; platform.machine = lambda: 'x86_64'; "
               "from PyInstaller.__main__ import run; run()")

#: Loads the packages it is told, one after the other. Rosetta translates a library when a
#: process first loads it and keeps the result, so the next process to load it does not
#: wait. A package that does not load is said and left: whoever needs it says so too.
LOAD = ("import importlib, sys\n"
        "for name in sys.argv[1:]:\n"
        "    try:\n"
        "        importlib.import_module(name)\n"
        "    except Exception as error:\n"
        "        print(name, repr(error))\n")


def translated(run=subprocess.run) -> bool:
    """Whether this is an Intel process on Apple Silicon."""
    if (sys.platform, platform.machine()) != ("darwin", "x86_64"):
        return False
    answer = run(["/usr/sbin/sysctl", "-n", "sysctl.proc_translated"], capture_output=True, text=True)
    return answer.stdout.strip() == "1"


def python_can_be_native() -> bool:
    """Whether this translated Python could be the machine's own process: python.org's has
    both halves, some have the Intel one only."""
    return sysconfig.get_platform().endswith("universal2") and translated()


def native(command) -> list:
    """*command*, a Python program that loads no compiled package, as the machine's own
    process."""
    return [*NATIVE, *command] if python_can_be_native() else list(command)


def pyinstaller(command) -> list:
    """*command*, a ``<python> ... -m PyInstaller ...``, with PyInstaller's own process
    native. The app comes out the same, file by file (docs/reference/ci-workflows.md)."""
    if not python_can_be_native():
        return list(command)
    at = command.index("-m")
    return [*NATIVE, *command[:at], "-c", PYINSTALLER, *command[at + 2:]]
