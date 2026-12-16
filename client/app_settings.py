"""
Global (cross-account) settings for WinZapp multi-account (client/app_settings.py)
==================================================================================

A handful of settings are install-wide, not per-account (plan Zad 2.3): the UI
language, the auto-updater toggle, the tray-icon toggle, Windows autostart, and
the shared WPPConnect host configuration.  The Node port is per-account because
each account process owns a separate local Node server.
These live in ``global/app.json`` so every account process reads/writes the SAME
value; everything else stays in each account's own settings.json.

``split_legacy_settings`` extracts the global keys out of a pre-split flat
settings.json during migration, returning (global_dict, remaining_per_account).

Guarded to global keys only (get/set raise KeyError on a per-account key) so a
caller can't accidentally route a per-account setting through the shared file.
Writes are atomic (tmp+fsync+os.replace); a corrupt file falls back to defaults.
On the wx thread neither reads nor writes wait for another process: reads go
ahead without the lock, changes are written down (core/shared_changes.py) and
put in the file by core/write_behind.py.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
import uuid
from typing import Any

from coord_locks import LockTimeout, app_settings_lock
from core import shared_changes, write_behind

_FILE = "app.json"
#: When each value was chosen (core/shared_changes.py). Not a setting.
_STAMPS = "_changed"
#: Longest a write on the main thread waits for another process when there is no
#: main loop to hold it for (core/write_behind.py).
UI_LOCK_TIMEOUT = 1.0
#: A read on the main thread does not wait: it goes ahead without the lock.
UI_READ_TIMEOUT = 0.0
#: A replace and an open of the file that met: tried again this often.
_COLLISION_TRIES = 25
_COLLISION_WAIT = 0.02

# Global keys and their defaults. 'general.*' names are flattened here; the
# connection block is namespaced with its original keys.
_DEFAULTS: dict[str, Any] = {
    "language": "",
    # Only preferences and consent; credentials have a separate encrypted store.
    "ai_media": {},
    "message_translation": {},
    "call_translation": {},
    "updates_enabled": True,
    # Opt-in to the alpha channel (one build per commit landed on main, see
    # .github/workflows/alpha-release.yml). Global rather than per-account for
    # the same reason updates_enabled is: one install, one binary — an account
    # can't be on a different build of WinZapp than its siblings. Off by
    # default; alpha builds are untested by definition.
    "alpha_updates_enabled": False,
    # Download WinZapp and WPPConnect Server updates with no progress window
    # and only interrupt the app to install (update_background.py). Global for
    # the same reason as the two above: the install and its api/ are shared.
    "background_update_downloads": False,
    # Download updates with no question and install them when the user exits
    # WinZapp, without starting it again (update_on_exit.py). Global like the
    # options above.
    "update_on_exit": False,
    # What a WinZapp update downloaded in the background does when it
    # finishes: "ask" to install it now (the long-standing behaviour) or
    # "notify" only (update_replace.py). Global like the options above.
    "update_ready_action": "ask",
    # Offer every upstream WPPConnect Server release, not only the approved
    # ones (core/wpp_upstream.py). Global because api/ is shared.
    "wpp_all_updates": False,
    "show_tray_icon": True,
    # The older on/off form of close_action below; no longer edited, only read
    # while close_action is "" (main_window/close_action.py).
    "background_on_close": True,
    # What closing the window does: "background", "exit" or "ask". "" means
    # not chosen yet: background_on_close above decides (main_window/close_action.py).
    "close_action": "",
    # Settings > Interface: run without WinZapp's wx.Accessible objects, so
    # NVDA's Tab is faster but button shortcuts are no longer announced
    # (core/accessible_ab.py, issue #992). Read at startup: needs a restart.
    "remove_button_shortcuts": False,
    "autostart": False,
    # Start with the window hidden in the tray (main_window/start_hidden.py).
    "start_hidden": False,
    # Open every paired account (in the background) whenever WinZapp starts,
    # not only the one that would open. Edited by the account manager's check
    # box; has no legacy flat-settings equivalent, so it is not in
    # _GENERAL_GLOBAL.
    "connect_all_accounts": False,
    # The installed build registers itself for whatsapp: links once
    # (core/whatsapp_link_association.py); after that the Settings check box
    # is the only thing that changes it, so turning it off sticks.
    "whatsapp_links_auto_registered": False,
    # install-wide one-time setup prompts (asked once per install, NOT per
    # account — a new account must not re-ask autostart/hotkey/api-type).
    "first_run": True,
    "hotkey_first_run_asked": False,
    "api_type_first_run_asked": False,
    "neonize_offer_asked": False,   # the one-time "Neonize is available" notice
    "switch_behavior": "single",  # "single" (ocultar para a bandeja) ou "keep_open" (manter ambas abertas)
    # Shared WPPConnect host configuration. The port remains per-account.
    "wpp_server": "http://127.0.0.1",
    "wpp_ws_server": "ws://127.0.0.1",
    # Same default as client/core/utils.py DEFAULT_SETTINGS / settings_default.json
    # — a blank key makes /api/<token>//generate-token (double slash) → HTTP 404
    # on every new-account pairing under the multi-account flow.
    "wpp_api_key": "70733f08be1ed195bda1c31b6e135f5ebeb9fb8c6c28530a3a46e4093357b037",
    "wpp_custom_api": False,
    # The connection engine ("wppconnect", "neonize" or "custom",
    # core/connection_engine.py). Global like the keys above: one install, one
    # engine. "" means not stored yet; _apply_global_settings() fills it in
    # from the connection keys an older install already had.
    "wpp_engine": "",
    # The port of the Neonize bridge, Settings > Advanced (core/
    # connection_engine.neonize_port). Global because the bridge is one process
    # per copy of WinZapp, shared by every account: a per-account port would
    # leave the second account unable to reach it. 0 means the default
    # (connection_engine.NEONIZE_PORT). Applies the next time WinZapp starts.
    "neonize_port": 0,
    # Where the Whisper transcription models are downloaded to. Global rather
    # than per-account because the files themselves are shared — a single model
    # is up to 3 GB, which is exactly why model_store.default_models_dir() puts
    # them under global_dir() — so one account pointing somewhere else while
    # its siblings keep reading the old folder is not a state that means
    # anything. Empty means "the default folder": see
    # core.transcription.preferences.resolve_models_dir() for why the resolved
    # path is deliberately not written here. Key name mirrored by that module's
    # MODELS_DIR_SETTING, and a test pins the two spellings together.
    "transcription_models_dir": "",
    # Whisper models the user already had in folders of their own (another
    # program's download, the Hugging Face cache) and pointed WinZapp at
    # instead of downloading them again. Install-wide for the same reason as
    # the folder above: the files belong to the machine, not to an account.
    # A list of plain dicts, read and written only by
    # core.transcription.external_models, whose EXTERNAL_MODELS_SETTING
    # mirrors this key name (pinned by a test).
    "transcription_external_models": [],
    # Folders of CUDA libraries / whisper.cpp builds downloaded earlier (another
    # copy of WinZapp's cuda_runtime and whisper_cpp_runtime folders) that
    # WinZapp reuses instead of downloading them again. Install-wide like the
    # models: the files belong to the machine. "" means none. Read and written
    # through core.transcription.reused_runtimes, whose CUDA_SETTING and
    # WHISPER_CPP_SETTING mirror these names (pinned by a test).
    "transcription_cuda_extra_dir": "",
    "transcription_whisper_cpp_extra_dir": "",
    # The keyboard shortcut overrides ({shortcut id: [modifiers, key] or
    # None}), a whole section of settings.json mirrored into every account
    # (core/shared_shortcuts.py): the same person types in every account, and
    # "switch to account N" only means something if every account answers to
    # the same key. Name pinned to core.keyboard_shortcuts.SECTION by a test.
    "keyboard_shortcuts": {},
    # The virtual buffer's system-wide keys ({general setting key: {"vk",
    # "mod"}}) for every account that shares its shortcuts
    # (core/virtual_buffer_accounts.py).
    "virtual_buffer_hotkeys": {},
}

# Which legacy general.* keys are global (the rest stay per-account).
_GENERAL_GLOBAL = ("language", "updates_enabled", "alpha_updates_enabled",
                   "background_update_downloads", "update_on_exit", "update_ready_action",
                   "wpp_all_updates",
                   "show_tray_icon", "background_on_close", "close_action", "remove_button_shortcuts",
                   "autostart", "start_hidden",
                   "first_run", "hotkey_first_run_asked", "api_type_first_run_asked",
                   "neonize_offer_asked",
                   "switch_behavior")
_CONNECTION_GLOBAL = ("wpp_server", "wpp_ws_server", "wpp_api_key", "wpp_custom_api",
                      "wpp_engine", "neonize_port")
# Whole top-level sections of settings.json that are install-wide; reconciled
# with the shared file by MainWindow._persist_global_settings() like the keys
# above, at self.settings[name].
_SECTION_GLOBAL = ("keyboard_shortcuts",)


#: {app.json path: newest change time this process has come across}.
_seen: dict = {}


def _default(key: str) -> Any:
    return copy.deepcopy(_DEFAULTS[key])


def _decode(content: bytes):
    entry = json.loads(content.decode("utf-8"))
    return float(entry["at"]), list(entry["operations"])


def _withdrawals(key: str, drop_consents, values) -> list:
    """The operations of a consent withdrawal (core/shared_changes.py)."""
    operations = [["withdraw", [key, field], value, []]
                  for field, value in (values or {}).items()]
    return operations + [["remove", [key, field], provider, True]
                         for provider in sorted(drop_consents or ())
                         for field in ("consented", "consented_text", "consented_writing",
                                       "consented_context", "consented_reply")]


def _decode_previous_removal(content: bytes):
    entry = json.loads(content.decode("utf-8"))
    return float(entry["at"]), _withdrawals(
        entry["key"], entry.get("drop_consents"), entry.get("values"))


class AppSettings:
    def __init__(self, global_dir: str):
        self.global_dir = os.path.abspath(global_dir)
        self._path = os.path.join(self.global_dir, _FILE)
        os.makedirs(self.global_dir, exist_ok=True)

    def _read_unlocked(self, strict: bool = False) -> dict:
        """The stored values; {} for a file that is absent or unreadable.

        `strict` keeps "absent" (nothing stored yet: the defaults are the
        truth) apart from "there and unreadable", which then raises OSError or
        ValueError instead of reading as the defaults.
        """
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            if strict:
                raise
            return {}
        if isinstance(data, dict):
            self._saw(self._stamps(data).values())
            return data
        if strict:
            raise ValueError("app.json does not hold an object")
        return {}

    def _queue(self):
        return write_behind.queue_for(self._path)

    @staticmethod
    def _stamps(data: dict) -> dict:
        stamps = data.get(_STAMPS)
        return dict(stamps) if isinstance(stamps, dict) else {}

    @classmethod
    def _apply(cls, data: dict, operations, at: float) -> None:
        """One change, onto *data*. One that does not fit is dropped: it would
        otherwise block every later write."""
        stamps = cls._stamps(data)
        try:
            for key in {operation[1][0] for operation in operations}:
                if key not in _DEFAULTS:
                    raise KeyError(key)
                data.setdefault(key, _default(key))
            shared_changes.apply_operations(data, operations, stamps, at)
        except Exception as exc:
            logging.error("[settings] a pending change was dropped: %s", type(exc).__name__)
            return
        if stamps:
            data[_STAMPS] = stamps

    @classmethod
    def _fold(cls, data: dict, pending) -> dict:
        for one in pending:
            cls._apply(data, one.change, one.at)
        return data

    def _pending(self) -> list:
        found = shared_changes.recorded(self.global_dir, _FILE, _decode)
        found += shared_changes.recorded(self.global_dir, _FILE, _decode_previous_removal,
                                         shared_changes.PREVIOUS_REMOVALS)
        journalled = [(path, at, operations) for path, (at, operations) in found]
        pending = write_behind.pending(self._queue(), journalled)
        self._saw(one.at for one in pending)
        return pending

    def _saw(self, times) -> None:
        newest = max((t for t in times if isinstance(t, (int, float))), default=0.0)
        if newest > _seen.get(self._path, 0.0):
            _seen[self._path] = newest

    def _time(self, data: dict, pending) -> float:
        """The time of a change made now: after everything it was made over."""
        known = [t for t in self._stamps(data).values() if isinstance(t, (int, float))]
        return shared_changes.next_time(max([0.0, *known, *(one.at for one in pending)]))

    def now(self) -> float:
        """The time to give a choice made now and written later (set(at=)):
        after everything this process has read. Touches no file, so it never
        waits, under whatever lock it is called."""
        return shared_changes.next_time(_seen.get(self._path, 0.0))

    def _view(self, key: str):
        """(value as the next change finds it, its time)."""
        pending = self._pending()
        data = self._read_disk(strict=False)
        at = self._time(data, pending)
        return self._fold(data, pending).get(key, _default(key)), at

    def _hold(self, operations, at: float, on_done=None, *, durable=False) -> None:
        """Write the change down, then have it put in app.json in the
        background."""
        path = None
        try:
            if operations:
                entry = json.dumps({"at": at, "operations": operations}, ensure_ascii=False)
                path = shared_changes.record(self.global_dir, _FILE, entry.encode("utf-8"),
                                             at, durable=durable)
        except OSError as exc:
            if durable:
                raise
            logging.warning("[settings] a change is held in memory only: %s errno=%s",
                            type(exc).__name__, exc.errno)
        self._queue().add(operations, self.commit, on_done, at=at, journal=path)

    def _written(self, pending) -> list:
        """Forget what is now on disk. Returns the callbacks to run."""
        for one in pending:
            if one.journal:
                shared_changes.forget(one.journal)
        return self._queue().done([one.item for one in pending if one.item is not None])

    def _read(self, strict: bool = False) -> dict:
        # Taken before the file is read: a change written in between is then
        # applied twice to the value returned, which leaves it the same,
        # instead of being missing from it.
        held = self._pending()
        return self._fold(self._read_disk(strict), held)

    def _read_disk(self, strict: bool) -> dict:
        on_ui = threading.current_thread() is threading.main_thread()
        try:
            with app_settings_lock(self.global_dir,
                                   timeout=UI_READ_TIMEOUT if on_ui else 10.0):
                return self._read_unlocked(strict)
        except LockTimeout:
            if not on_ui:
                raise
            # Writes replace the file atomically, so what is read is whole.
            # An open that collides with the replace is tried again; a file
            # that stays unreadable reports the lock, not the defaults.
            for _ in range(_COLLISION_TRIES):
                try:
                    return self._read_unlocked(strict=True)
                except (OSError, ValueError):
                    time.sleep(_COLLISION_WAIT)
            raise

    def _write(self, data: dict) -> None:
        tmp = f"{self._path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            # Windows refuses to replace a file someone is reading, and a UI
            # thread may read without the lock (_read()).
            for attempt in range(_COLLISION_TRIES):
                try:
                    os.replace(tmp, self._path)
                    break
                except PermissionError:
                    if attempt == _COLLISION_TRIES - 1:
                        raise
                    time.sleep(_COLLISION_WAIT)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    def get(self, key: str) -> Any:
        if key not in _DEFAULTS:
            raise KeyError(f"{key!r} is not a global setting")
        # A copy, here and in update()/all(): the default of a list setting is
        # one object shared by the whole process, and a caller appending to
        # what it was handed would change the default for everybody after it.
        value = self._read().get(key, _default(key))
        # A blank api key was written by an early multi-account build and makes
        # /api/<token>//generate-token double-slash → HTTP 404 on pairing.
        # Treat empty as "unset" so the real default is used instead.
        if key == "wpp_api_key" and not value:
            return _DEFAULTS[key]
        return value

    def get_strict(self, key: str) -> Any:
        """get(), for a caller that acts on what is *missing* from the value.

        get() reads a file it could not open or parse as the defaults, which is
        right for a toggle and wrong for a list whose absent entries mean
        something: an empty list of external transcription models read during
        a moment the file was unreadable would have a stored choice of one of
        them rewritten to "automatic" for good. Raises OSError or ValueError
        for a file that is there and unreadable (and LockTimeout, like get());
        an absent file is the defaults, as always.
        """
        if key not in _DEFAULTS:
            raise KeyError(f"{key!r} is not a global setting")
        return self._read(strict=True).get(key, _default(key))

    def get_snapshot(self, key: str, strict: bool = False) -> Any:
        """Read a setting without waiting on another process's writer
        (*strict*: as get_strict())."""
        if key not in _DEFAULTS:
            raise KeyError(f"{key!r} is not a global setting")
        held = self._pending()
        with app_settings_lock(self.global_dir, timeout=0):
            data = self._read_unlocked(strict)
        return self._fold(data, held).get(key, _default(key))

    def set(self, key: str, value: Any, timeout: float = 10.0, at=None) -> None:
        """*at* (from now()): when the person chose it, if that was earlier."""
        value = copy.deepcopy(value)  # it may be written after the caller moves on
        self.update(key, lambda current: copy.deepcopy(value), timeout=timeout, at=at)

    def update(self, key: str, change, timeout: float = 10.0, on_done=None,
               at=None) -> Any:
        """Replace `key` with `change(current value)`, as one locked step.

        The atomic update for the nested install-wide values several account
        processes write to (the `ai_media` preferences, the list of external
        transcription models). get() followed by set() is two acquisitions of
        the lock with a gap between them, which is fine for a scalar the user
        sets from one dialog and wrong for a list two account processes can
        each append to: both read the same list, each writes back its own
        addition, and one of the two is silently lost.

        `change` runs once; what it altered is what gets written, value by
        value (core/shared_changes.py). Returns the new value. On the wx thread
        of a running window the write is made in the background and
        `on_done` runs once the file holds it.
        """
        if key not in _DEFAULTS:
            raise KeyError(f"{key!r} is not a global setting")
        if write_behind.on_wx_thread():
            old, now = self._view(key)
            at = now if at is None else at
            operations = shared_changes.diff(old, change(copy.deepcopy(old)), [key])
            if operations or on_done:
                self._hold(operations, at, on_done)
            data = {key: copy.deepcopy(old)}
            self._apply(data, operations, at)
            return data[key]
        with app_settings_lock(self.global_dir, timeout=timeout):
            held = self._pending()
            data = self._read_unlocked()
            now = self._time(data, held)
            data = self._fold(data, held)
            old = data.get(key, _default(key))
            operations = shared_changes.diff(old, change(copy.deepcopy(old)), [key])
            data.setdefault(key, old)
            self._apply(data, operations, now if at is None else at)
            self._write(data)
            callbacks = self._written(held)
        write_behind.run(callbacks + ([on_done] if on_done else []))
        return data[key]

    def revoke(self, key: str, *, drop_consents=(), values=None) -> None:
        """Withdraw consent: forget it for the providers in *drop_consents*, or
        set the fields in *values*, whether or not the file holds a grant yet.
        It is written down and on the disk before this returns, so it cannot be
        lost if the process ends. Raises OSError if that could not be done."""
        if key not in _DEFAULTS:
            raise KeyError(f"{key!r} is not a global setting")
        operations = _withdrawals(key, drop_consents, values)
        _value, at = self._view(key)
        if write_behind.on_wx_thread():
            self._hold(operations, at, durable=True)
            return
        with app_settings_lock(self.global_dir):
            held = self._pending()
            data = self._fold(self._read_unlocked(), held)
            self._apply(data, operations, at)
            self._write(data)
            callbacks = self._written(held)
        write_behind.run(callbacks)

    def keep(self, key: str, value: Any, at=None) -> None:
        """Write down a choice that could not be put in app.json, for the next
        write of it (at exit, when there is no time left)."""
        old, now = self._view(key)
        operations = shared_changes.diff(old, value, [key])
        if operations:
            self._hold(operations, now if at is None else at, durable=True)

    def resume_pending(self) -> None:
        """Write, in the background, changes an earlier run could not."""
        for one in self._pending():
            if one.item is None:
                self._queue().add(one.change, self.commit, at=one.at, journal=one.journal)

    def commit(self, timeout: float = 10.0) -> None:
        """Write the held changes, if any."""
        with app_settings_lock(self.global_dir, timeout=timeout):
            held = self._pending()
            if not held:
                return
            try:
                data = self._read_unlocked(strict=True)
            except ValueError:
                data = {}  # corrupt: it falls back to the defaults anyway
            # An OSError leaves the changes held: writing now would replace a
            # file that is only busy with the held keys alone.
            self._write(self._fold(data, held))
            callbacks = self._written(held)
        write_behind.run(callbacks)

    def all(self) -> dict:
        merged = copy.deepcopy(_DEFAULTS)
        merged.update({k: v for k, v in self._read().items() if k in _DEFAULTS})
        # Blank stored api key → fall back to the real default (see get()).
        if not merged.get("wpp_api_key"):
            merged["wpp_api_key"] = _DEFAULTS["wpp_api_key"]
        return merged


def split_legacy_settings(legacy: dict) -> tuple[dict, dict]:
    """Extract global keys from a flat legacy settings.json.

    Returns (global_dict, per_account_dict). The per-account dict is a copy of
    ``legacy`` with the global keys removed from its general/connection blocks.
    """
    import copy

    per = copy.deepcopy(legacy)
    glob: dict = {}

    general = per.get("general", {})
    for k in _GENERAL_GLOBAL:
        if k in general:
            glob[k] = general.pop(k)

    connection = per.get("connection", {})
    for k in _CONNECTION_GLOBAL:
        if k in connection:
            glob[k] = connection.pop(k)
    # Keep account-specific connection values such as wpp_port.
    if not connection:
        per.pop("connection", None)

    return glob, per
