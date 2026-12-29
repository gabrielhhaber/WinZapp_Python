"""The Neonize engine in WinZapp.app: the frozen bridge in
Contents/Resources/neonize_bridge.

The bridge is the same program the Windows build ships as
neonize_bridge.exe (winzapp_tools/bridge_build.py freezes it with PyInstaller
from neonize_bridge/.venv, which neonize_bridge/prepare.py makes and fills
with WinZapp's build of neonize: on the Mac, neonize-darwin-<arch>.dylib,
compiled from source here, so the build needs Go). It sits in
Contents/Resources like the WPPConnect runtime, and runs from there: it writes
only to its data folder in Application Support (client/core/
neonize_bridge_process.py data_dir). winzapp_mac/paths_mac.py points
resource_path("neonize_bridge") at it.

The freezing itself is winzapp_tools/bridge_freeze.py, shared with Linux.

libmagic is not bundled: without Homebrew's, the bridge takes mimetypes from
the file signature (neonize_bridge/media_probe.py ensure_magic_module).
"""

import os
import signal  # noqa: F401  (the tests read the signals from here)
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from winzapp_tools.bridge_freeze import (  # noqa: E402,F401
    EXECUTABLE, FOLDER, LOG_TAIL, BridgeBundle, Freezing, stop)

#: neonize's name for each Mac architecture (neonize_bridge/neonize_platform.py)
NEONIZE_ARCH = {"arm64": "arm64", "x86_64": "amd64"}

def library_name(arch: str) -> str:
    """The dylib neonize loads on this Mac."""
    return f"neonize-darwin-{NEONIZE_ARCH[arch]}.dylib"


def bundled_dir(app: str) -> str:
    return os.path.join(app, "Contents", "Resources", FOLDER)


_bundle = BridgeBundle(library_name=library_name, bundled_dir=bundled_dir,
                       go_hint='brew install go', script=__file__)
problems = _bundle.problems
require_go = _bundle.require_go
freeze = _bundle.freeze
install = _bundle.install
bundle = _bundle.bundle
start = _bundle.start
finish = _bundle.finish
main = _bundle.main


if __name__ == "__main__":
    main()
