"""Install-wide encrypted AI credentials. Never uses an account's secret.key.

Like the portable token vault, this protects accidental disclosure of the data
file, not theft of the entire installation (the encryption key lives beside it).
Corrupt/missing keys fail closed; we never replace a key covering existing data.
On the wx thread reads do not wait for another process and writes are held and
made in the background (core/write_behind.py).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
import uuid

from cryptography.fernet import Fernet, InvalidToken
from coord_locks import LockTimeout, app_settings_lock
from core import shared_changes, write_behind
from core.ai_media.config import KEYED_PROVIDERS

# A replace or unlink and an open of the file that met: tried again this often.
_COLLISION_TRIES = 25
_COLLISION_WAIT = 0.02


class CredentialError(RuntimeError):
    def __init__(self):
        super().__init__("ai_error_credentials")


class CredentialStore:
    basename = "ai_credentials"

    def __init__(self, directory):
        self.directory = Path(directory)
        self.key_path = self.directory / (self.basename + ".key")
        self.data_path = self.directory / (self.basename + ".enc")

    def _cipher(self, create=False):
        if not self.key_path.exists():
            if not create or self.data_path.exists():
                raise CredentialError()
            self._atomic(self.key_path, Fernet.generate_key())
        return Fernet(self.key_path.read_bytes())

    def _read(self):
        if not self.data_path.exists():
            return {}
        value = json.loads(self._cipher().decrypt(self.data_path.read_bytes()))
        if not isinstance(value, dict) or any(
            not self._accepts(k) or not isinstance(v, str)
            for k, v in value.items()
        ):
            raise CredentialError()
        return value

    @staticmethod
    def _accepts(provider):
        # A local server's key goes to LocalCredentialStore: an older build
        # reading this vault would take its name for a damaged store.
        return isinstance(provider, str) and provider in KEYED_PROVIDERS

    def _provider(self, provider):
        if not self._accepts(provider):
            raise CredentialError()

    def _queue(self):
        return write_behind.queue_for(str(self.data_path))

    @staticmethod
    def _fold(data, held, stamps):
        """*data* with the pending changes, each (changes, wipe): wipe is None,
        "delete" (no file left) or "reset" (a new one). *stamps*, {provider or
        "*" for a wipe: time}, keeps an older change off a newer one and is
        updated in place."""
        for one in held:
            changes, wipe = one.change

            def superseded(provider):
                return any(shared_changes.is_newer(stamps.get(name), one.at)
                           for name in (provider, "*"))

            if wipe:
                data = {p: v for p, v in data.items()
                        if shared_changes.is_newer(stamps.get(p), one.at)}
                if not shared_changes.is_newer(stamps.get("*"), one.at):
                    stamps["*"] = one.at
            for provider, value in changes.items():
                if (value is None or value) and not superseded(provider):
                    stamps[provider] = one.at
                    if value is None:
                        data.pop(provider, None)
                    else:
                        data[provider] = value
        return data

    @property
    def _stamps_path(self):
        return self.directory / (self.basename + ".stamps")

    def _read_stamps(self):
        try:
            value = json.loads(self._stamps_path.read_bytes())
        except (FileNotFoundError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def _journal_cipher(self, create=False):
        """Pending changes hold keys, so they are encrypted like the vault,
        with a key of their own: a reset replaces the vault's."""
        path = Path(shared_changes.folder(self.directory)) / (self.basename + ".journal-key")
        while True:
            if create and not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                shared_changes.create_once(str(path), Fernet.generate_key())
            content = path.read_bytes()
            try:
                return Fernet(content)
            except ValueError:
                # Damaged, and nothing sealed with it can be read again: move
                # to a next name, the same one for every account.
                path = path.with_name(f"{path.name}-{hashlib.sha1(content).hexdigest()[:8]}")

    def _decode(self, content):
        entry = json.loads(self._journal_cipher().decrypt(content))
        changes = {p: v for p, v in entry["changes"].items() if self._accepts(p)}
        return float(entry["at"]), (changes, entry["wipe"])

    def _decode_previous_removal(self, content):
        entry = json.loads(content)
        removed = {p: None for p in entry.get("delete", []) if self._accepts(p)}
        return float(entry["at"]), (removed, entry.get("wipe"))

    def _pending(self):
        found = shared_changes.recorded(self.directory, self.data_path.name, self._decode)
        found += shared_changes.recorded(
            self.directory, self.data_path.name, self._decode_previous_removal,
            shared_changes.PREVIOUS_REMOVALS)
        journalled = [(path, at, change) for path, (at, change) in found]
        return write_behind.pending(self._queue(), journalled)

    def _time(self, pending):
        """The time of a change made now: after everything already known."""
        try:
            stamps = self._read_stamps()
        except OSError:
            stamps = {}
        known = [t for t in stamps.values() if isinstance(t, (int, float))]
        return shared_changes.next_time(max([0.0, *known, *(one.at for one in pending)]))

    def _view(self):
        """What the vault holds, pending changes included. Raises as _read()."""
        held = self._pending()  # before the file: see AppSettings._read
        if not any(one.change[1] for one in held):
            data = self._read_file()
        else:
            try:  # being discarded: unreadable is no reason to fail
                data = self._read_file()
            except (OSError, ValueError, TypeError, InvalidToken, RuntimeError):
                data = {}
        try:
            stamps = self._read_stamps()
        except OSError:
            stamps = {}
        return self._fold(data, held, stamps)

    def _read_file(self):
        on_ui = threading.current_thread() is threading.main_thread()
        try:
            with app_settings_lock(str(self.directory), timeout=0 if on_ui else 10.0):
                return self._read()
        except LockTimeout:
            if not on_ui:
                raise
            # Each file is replaced atomically, but there are two: another
            # account's reset can be between them.
            for _ in range(_COLLISION_TRIES):
                try:
                    return self._read()
                except (OSError, ValueError, InvalidToken, CredentialError):
                    time.sleep(_COLLISION_WAIT)
            raise

    def get(self, provider):
        if type(self) is CredentialStore and LocalCredentialStore._accepts(provider):
            return LocalCredentialStore(self.directory).get(provider)
        self._provider(provider)
        try:
            return self._view().get(provider, "")
        except (OSError, ValueError, TypeError, InvalidToken, RuntimeError):
            raise CredentialError() from None

    def saved(self):
        """The providers that have a key saved. An unreadable store reports
        none: the actions that need a key then simply are not offered."""
        try:
            return frozenset(p for p, v in self._view().items() if v)
        except (OSError, ValueError, TypeError, InvalidToken, RuntimeError):
            return frozenset()

    def set(self, provider, value):
        """Blank input preserves an existing key; deletion is explicit."""
        self._provider(provider)
        value = value.strip()
        if not value:
            return
        if len(value) > 4096 or any(c.isspace() for c in value):
            raise CredentialError()
        self.apply({provider: value})

    def delete(self, provider):
        self._provider(provider)
        self.apply({provider: None})

    def reset(self):
        """Explicitly discard every key, including an unreadable store.

        UI requires separate confirmation.
        """
        if write_behind.on_wx_thread():
            try:
                self._hold(({}, "delete"))
            except OSError:
                raise CredentialError() from None
            return
        try:
            self._write_held(({}, "delete"))
        except (OSError, RuntimeError):
            raise CredentialError() from None

    def apply(self, changes, *, reset=False):
        """Validate all drafts first, then atomically write every provider.

        On the wx thread of a running window the write is held: what can be
        told now (a bad key, a store that cannot be read) is raised now.
        """
        for provider, value in changes.items():
            self._provider(provider)
            if value and (not isinstance(value, str) or len(value) > 4096 or any(c.isspace() for c in value)):
                raise CredentialError()
        if not changes and not reset:
            return  # nothing staged: an unreadable store must not block unrelated Settings
        operation = (dict(changes), "reset" if reset else None)
        try:
            if write_behind.on_wx_thread():
                if not reset:
                    self._view()
                    if self.data_path.exists():
                        self._cipher()
                self._hold(operation)
            else:
                self._write_held(operation)
        except (OSError, ValueError, TypeError, InvalidToken, RuntimeError):
            raise CredentialError() from None

    def _hold(self, operation):
        """Write *operation* down, then have it put in the vault in the
        background. A removal that cannot be written down is refused."""
        changes, wipe = operation
        removes = wipe or any(value is None for value in changes.values())
        at = self._time(self._pending())
        path = None
        try:
            entry = json.dumps({"at": at, "changes": changes, "wipe": wipe}).encode()
            path = shared_changes.record(
                self.directory, self.data_path.name,
                self._journal_cipher(create=True).encrypt(entry), at, durable=bool(removes))
        except (OSError, ValueError):
            if removes:
                raise OSError("a removal could not be saved") from None
        self._queue().add(operation, self.commit, at=at, journal=path)

    def resume_pending(self):
        """Write, in the background, changes an earlier run could not."""
        for one in self._pending():
            if one.item is None:
                self._queue().add(one.change, self.commit, at=one.at, journal=one.journal)

    def commit(self, timeout: float = 10.0):
        """Write the held changes, if any."""
        self._write_held(timeout=timeout)

    def _write_held(self, operation=None, timeout: float = 10.0):
        """Under the lock: the held changes and then *operation*, as one write."""
        self.directory.mkdir(parents=True, exist_ok=True)
        with app_settings_lock(str(self.directory), timeout=timeout):
            held = self._pending()
            operations = list(held)
            if operation is not None:
                operations.append(write_behind.Pending(operation, self._time(held)))
            if not operations:
                return
            wipes = [one.change[1] for one in operations if one.change[1]]
            stamps = self._read_stamps()
            if not wipes:
                data = self._read()
            else:
                try:
                    data = self._read()
                except (ValueError, TypeError, InvalidToken, CredentialError):
                    data = {}  # unreadable for good: that is what a reset is for
                except OSError:
                    # Only busy. Keys chosen after the reset must survive it.
                    oldest = min(one.at for one in operations)
                    if any(shared_changes.is_newer(t, oldest) for t in stamps.values()):
                        raise
                    data = {}
            data = self._fold(data, operations, stamps)
            # Before the data: a retry applies the same change again, while data
            # without its time could be overwritten by an older one.
            self._atomic(self._stamps_path, json.dumps(stamps).encode())
            write = True
            if wipes:
                # Data BEFORE the key: an interrupted reset cannot strand data
                # under a new key.
                self._unlink(self.data_path)
                self._unlink(self.key_path)
                write = bool(data) or wipes[-1] == "reset"
            if write:
                cipher = self._cipher(create=True)
                self._atomic(self.data_path, cipher.encrypt(json.dumps(data).encode()))
            for one in held:
                if one.journal:
                    shared_changes.forget(one.journal)
            callbacks = self._queue().done([one.item for one in held if one.item is not None])
        write_behind.run(callbacks)

    @staticmethod
    def _unlink(path):
        for attempt in range(_COLLISION_TRIES):
            try:
                path.unlink(missing_ok=True)
                return
            except PermissionError:
                if attempt == _COLLISION_TRIES - 1:
                    raise
                time.sleep(_COLLISION_WAIT)

    @staticmethod
    def _atomic(path, data):
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with open(tmp, "xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            # Windows refuses to replace a file someone is reading, and the wx
            # thread may read without the lock (_read_file()).
            for attempt in range(_COLLISION_TRIES):
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if attempt == _COLLISION_TRIES - 1:
                        raise
                    time.sleep(_COLLISION_WAIT)
        finally:
            tmp.unlink(missing_ok=True)


class TranslationCredentialStore(CredentialStore):
    """Translation-only keys stay out of the vault older builds read."""
    basename = "translation_credentials"

    @staticmethod
    def _accepts(provider):
        return isinstance(provider, str) and (
            provider in TRANSLATION_ONLY_PROVIDERS
            or re.fullmatch(r"translation_[0-9a-f]{64}", provider) is not None
        )


class LocalCredentialStore(CredentialStore):
    """The keys of the servers the person runs (Jan, llama.cpp with --api-key):
    optional, one per server and address (``local_credential``), and out of the
    vault older builds read."""
    basename = "local_ai_credentials"

    @staticmethod
    def _accepts(provider):
        return isinstance(provider, str) and re.fullmatch(r"local_[0-9a-f]{64}", provider) is not None


def local_credential(provider, base_url):
    """The name a local server's key is saved under: the address is part of it,
    so a key saved for one address is never sent to another."""
    return "local_" + hashlib.sha256(f"{provider} {base_url}".encode()).hexdigest()


#: Keys only message translation uses: Grok's and the translation services'
#: (core/text_translation/services.py). An older build reading this vault
#: ignores names it does not know.
TRANSLATION_ONLY_PROVIDERS = frozenset(("grok", "deepl", "google_cloud", "microsoft"))


#: Every vault there is: whoever acts on all of them (startup, a reset) reads
#: this, so a new one cannot be left out.
VAULTS = (CredentialStore, LocalCredentialStore, TranslationCredentialStore)


def store_for_translation(shared_store, provider):
    if CredentialStore._accepts(provider):
        return shared_store
    return TranslationCredentialStore(shared_store.directory)


def apply_with_translation(shared_store, changes, *, reset=False):
    """Write staged keys, each to its vault: the AI providers' keys to the
    store older builds read, the local servers' keys to theirs, Grok's and
    custom endpoints' keys to the translation store (an older build would read
    them as a damaged store). A reset empties all of ``VAULTS``."""
    if any(not any(kind._accepts(provider) for kind in VAULTS) for provider in changes):
        raise CredentialError()
    for kind in VAULTS:
        own = {provider: key for provider, key in changes.items() if kind._accepts(provider)}
        if kind is CredentialStore:
            if own or reset:
                shared_store.apply(own, reset=reset)
        elif own:
            kind(shared_store.directory).apply(own, reset=reset)
        elif reset:
            # Always: asking first whether there is anything to discard can
            # miss a key another thread is writing at that moment.
            kind(shared_store.directory).reset()
