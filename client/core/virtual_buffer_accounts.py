"""Virtual buffer with several accounts: who holds the keys, which accounts
the Accounts buffer lists (issue #1037).

Each account is its own process, and Windows gives a key combination to one
process at a time. So exactly one account holds the virtual buffer's keys.
That account is written in ``global/virtual_buffer_keys.json`` (account id,
pid and the process's start time), under ``virtual_buffer_lock``. The file
settles who holds the keys when several accounts start together; between
running accounts, the keys pass over IPC (``ipc.request_virtual_buffer_take``),
and the account that takes them writes itself into the file.

Nothing here knows about wx; the window side is
``main_window/virtual_buffer_accounts.py``.
"""

import json
import logging
import os

from coord_locks import virtual_buffer_lock

OWNER_FILE = "virtual_buffer_keys.json"


def _owner_path(global_dir: str) -> str:
    return os.path.join(global_dir, OWNER_FILE)


def _read_owner(global_dir: str):
    try:
        with open(_owner_path(global_dir), encoding="utf-8") as f:
            owner = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(owner, dict) or not isinstance(owner.get("account_id"), str):
        return None
    return owner


def _write_owner(global_dir: str, account_id: str, identity) -> None:
    pid, create_time = identity
    tmp = _owner_path(global_dir) + f".{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"account_id": account_id, "pid": pid, "create_time": create_time}, f)
    os.replace(tmp, _owner_path(global_dir))


def _owner_alive(owner, is_alive) -> bool:
    try:
        return bool(is_alive(int(owner["pid"]), float(owner["create_time"])))
    except (KeyError, TypeError, ValueError):
        return False


def claim_keys(global_dir: str, account_id: str, identity, is_alive) -> bool:
    """Take the keys unless another running account holds them.

    *identity* is this process's ``(pid, create_time)``; *is_alive(pid,
    create_time)* tells whether the holder written in the file still runs
    (a crashed holder leaves the file behind)."""
    with virtual_buffer_lock(global_dir):
        owner = _read_owner(global_dir)
        if (owner is not None and owner["account_id"] != account_id
                and _owner_alive(owner, is_alive)):
            return False
        _write_owner(global_dir, account_id, identity)
        return True


def take_keys(global_dir: str, account_id: str, identity) -> None:
    """Another account hands its keys over: this one holds them now."""
    with virtual_buffer_lock(global_dir):
        _write_owner(global_dir, account_id, identity)


def release_keys(global_dir: str, account_id: str) -> None:
    """This account lets go of the keys: the file is emptied if it still
    names this account, so the next account to turn the buffer on claims them."""
    with virtual_buffer_lock(global_dir):
        owner = _read_owner(global_dir)
        if owner is not None and owner["account_id"] == account_id:
            try:
                os.remove(_owner_path(global_dir))
            except OSError:
                logging.exception("[virtual_buffer] could not release the keys file")


def settings_enable_buffer(settings_file: str) -> bool:
    """Whether another account's saved settings turn its virtual buffer on."""
    try:
        with open(settings_file, encoding="utf-8") as f:
            settings = json.load(f)
        return bool(settings.get("accessibility", {}).get("virtual_buffer_enabled", False))
    except (OSError, ValueError, AttributeError):
        return False


def buffer_accounts(paired, own_id: str, enabled_others) -> list:
    """The Accounts buffer's items, ``(account id, name)``, in the order of
    the Accounts menu: this account and the running ones with the virtual
    buffer on. *paired* are the registry's accounts, already in order."""
    wanted = set(enabled_others) | {own_id}
    return [(a["id"], a.get("name") or "") for a in paired if a.get("id") in wanted]
