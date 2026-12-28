"""Replacing a small JSON file that several account processes read.

Used by the cross-process records of node_coord.py and update_coord.py, which
hold their lock while they write. Other writers in the client differ on
purpose (what they do when it fails, whether they wait for the disk).
"""

import json
import os
import uuid


def replace_json(path: str, payload: dict) -> None:
    """Write *payload* and put it in place of *path* at once: a reader sees the
    old file or the new one, never half of it. Raises what the disk raises."""
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
