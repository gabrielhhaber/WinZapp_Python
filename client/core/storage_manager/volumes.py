"""Free space of the disks WinZapp's files are on (metadata only, no file is read).

The scan lists logical sizes; how much room is left on the disk is a separate
fact and the one that decides whether a download or an update can finish. Each
disk is reported once however many of the places are on it.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
import shutil


@dataclass(frozen=True)
class Volume:
    place: str        # "data", "program" or "temp"
    free: int
    total: int


def _identity(path):
    try:
        return os.stat(path).st_dev
    except OSError:
        return None


def volume_report(places, usage=shutil.disk_usage):
    """*places* is [(place, path)] in the order they are listed. A path that
    cannot be read is left out; a disk already reported for an earlier place is
    not repeated. Never raises."""
    seen, result = set(), []
    for place, path in places:
        if not path:
            continue
        identity = _identity(path)
        key = identity if identity is not None else os.path.normcase(os.path.abspath(path))
        if key in seen:
            continue
        try:
            usage_info = usage(path)
        except (OSError, ValueError):
            continue
        seen.add(key)
        result.append(Volume(place, int(usage_info.free), int(usage_info.total)))
    return tuple(result)


def places_from_roots(roots, temp_dir):
    """The three places worth a line: where this account's data is, where the
    program is, and where the temporary files go."""
    by_key = {root.key: root.path for root in roots}
    return [("data", by_key.get("account")), ("program", by_key.get("program")),
            ("temp", temp_dir)]
