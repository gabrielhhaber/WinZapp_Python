"""Whether an update fits, asked before any WinZapp closes for it.

The new WinZapp.exe and _internal are written beside the installed ones
(core/update_core_swap.py), so both exist for a moment; every other file is
written over the one it replaces. Found out only by the script, a full disk
means WinZapp closed, waited and came back in the old version.
"""

import os
import shutil

#: For what the other folders grew by, and for the log and the receipts.
MARGIN = 200 * 1024 * 1024


def _core_size(source_dir):
    total = os.path.getsize(os.path.join(source_dir, "WinZapp.exe"))
    for folder, _dirs, files in os.walk(os.path.join(source_dir, "_internal")):
        total += sum(os.path.getsize(os.path.join(folder, name)) for name in files)
    return total


def megabytes_needed_if_short(source_dir, install_dir, disk_usage=shutil.disk_usage):
    """0 when the update fits, else the megabytes that must be free for it. A
    size or a volume that cannot be read does not stop the update: the script
    changes nothing when it cannot stage the new files."""
    try:
        needed = _core_size(source_dir) + MARGIN
        if disk_usage(install_dir).free >= needed:
            return 0
    except OSError:
        return 0
    return needed // (1024 * 1024) + 1
