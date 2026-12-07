"""Hold exactly a wanted set of system-wide keys (call keys, virtual buffer keys).

Each key is one ``_HotkeyManager`` (main_window/win32_helpers.py), which owns
the Windows registration on a thread of its own. ``sync_hotkey_managers`` is
the bookkeeping only: the caller passes how to start one, so a test never
registers a real key.
"""

import logging


def sync_hotkey_managers(managers: dict, wanted: dict, start, label: str) -> None:
    """Make *managers* (``name -> (manager, (vk, mod))``) hold *wanted*
    (``name -> ((vk, mod), callback)``): release what is no longer wanted or
    moved to another key, then start what is missing with
    ``start(key, callback)``. A key that cannot be started is logged and
    left out, so one failure never blocks the others."""
    for name in list(managers):
        manager, key = managers[name]
        if name not in wanted or wanted[name][0] != key:
            manager.stop(wait=True)
            del managers[name]
    for name, (key, callback) in wanted.items():
        if name in managers:
            continue
        try:
            managers[name] = (start(key, callback), key)
        except Exception:
            logging.exception("[%s] could not register the %s key", label, name)


def release_hotkey_managers(managers: dict, label: str, wait: bool = False) -> None:
    """Let go of every key in *managers* now (shutdown), and empty it. With
    *wait* the keys are free on return, for another process to take them."""
    held = list(managers.values())
    managers.clear()
    for manager, _key in held:
        try:
            manager.stop(wait=wait)
        except Exception:
            logging.exception("[%s] could not release a key", label)
