"""Reading the folders of another copy of an account.

Shared by core/account_merge.py (a copy merged into this one) and
installed_account_copy.py (the installed copy next to a portable one).
"""

import json
import os


def same_dir(a, b) -> bool:
    """Whether both paths are one folder; False when that cannot be told."""
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except (OSError, ValueError):
        return False


def read_json(path):
    """What the file holds; None when it is missing or is not JSON."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None
