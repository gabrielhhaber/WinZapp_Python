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


def current_owner(global_dir: str):
    """The account id written as holding the keys, or None."""
    owner = _read_owner(global_dir)
    return owner["account_id"] if owner is not None else None


# ── Which keys: the install's or this account's ─────────────────────────────
#
# The keys follow Settings > Shortcuts' "use the same shortcuts in every
# account" check box (core/shared_shortcuts.py): checked, every account answers
# to the install's keys, kept in global/app.json under INSTALL_KEY ({setting
# key: {"vk", "mod"}}); unchecked, to its own in settings["general"]. A key the
# install never set falls back to the account's own. An unbound key is stored
# as {"vk": 0, "mod": 0}, never removed, so the fallback cannot bring an old
# key back.

INSTALL_KEY = "virtual_buffer_hotkeys"


def effective_general(general: dict, install, shared: bool) -> dict:
    """*general* with the buffer keys this account answers to."""
    if not shared or not isinstance(install, dict):
        return general
    from core.virtual_buffer import HOTKEY_SETTING_KEYS
    merged = dict(general)
    merged.update({k: v for k, v in install.items() if k in HOTKEY_SETTING_KEYS})
    return merged


def route_keys(changed: dict, install, shared_before: bool, shared_after: bool):
    """Where keys set in Settings go: ``(to the install, to this account)``.

    Checked, only the changed keys go to the install, so another account's
    change in between survives. Unchecking also copies every key the install
    holds into this account's own, so it keeps answering to the keys it had."""
    if shared_after:
        return dict(changed), {}
    to_own = dict(install) if shared_before and isinstance(install, dict) else {}
    to_own.update(changed)
    return {}, to_own
