"""The library path ffmpeg inherits from the frozen bridge on Linux."""

import os
import sys


def restore(environ=None, *, platform_name=None, frozen=None):
    """PyInstaller's bootloader puts the bundle's folder first in
    LD_LIBRARY_PATH and keeps what was there in LD_LIBRARY_PATH_ORIG. Put that
    back, so the system's ffmpeg loads the system's libraries. The bridge
    itself is unaffected: the loader read the variable when it started."""
    environ = os.environ if environ is None else environ
    platform_name = platform_name or sys.platform
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if not (frozen and platform_name.startswith("linux")):
        return
    original = environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if original:
        environ["LD_LIBRARY_PATH"] = original
    else:
        environ.pop("LD_LIBRARY_PATH", None)
