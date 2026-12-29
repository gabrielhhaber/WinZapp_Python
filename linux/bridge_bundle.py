"""The Neonize engine in the Linux bundle: the frozen bridge in neonize_bridge/,
with neonize-linux-<arch>.so compiled from source. The freezing itself is
winzapp_tools/bridge_freeze.py, shared with macOS.
"""

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from winzapp_tools.bridge_freeze import (  # noqa: E402,F401
    EXECUTABLE, FOLDER, LOG_TAIL, BridgeBundle, Freezing, stop)

NEONIZE_ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}


def library_name(arch: str) -> str:
    return f"neonize-linux-{NEONIZE_ARCH[arch]}.so"


def bundled_dir(app_dir: str) -> str:
    return os.path.join(app_dir, FOLDER)


_bundle = BridgeBundle(library_name=library_name, bundled_dir=bundled_dir,
                       go_hint='install it from https://go.dev/dl/', script=__file__)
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
