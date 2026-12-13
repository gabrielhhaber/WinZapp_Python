"""Install-wide encrypted AI credentials. Never uses an account's secret.key.

Like the portable token vault, this protects accidental disclosure of the data
file, not theft of the entire installation (the encryption key lives beside it).
Corrupt/missing keys fail closed; we never replace a key covering existing data.
On the wx thread reads do not wait for another process and writes are held and
made in the background (core/write_behind.py).
"""
from __future__ import annotations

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
        # A local server (Ollama, LM Studio) has no key, and an older build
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

    def _pending(self):
        journalled = [
            (path, entry["at"],
             ({p: None for p in entry.get("delete", []) if self._accepts(p)},
              entry.get("wipe")))
            for path, entry in shared_changes.pending_removals(self.directory,
                                                               self.data_path.name)]
        return write_behind.pending(self._queue(), journalled)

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
        """Queue *operation*; what it removes is written down first, so it
        outlives the process. Keys are never written there."""
        changes, wipe = operation
        at = time.time()
        removed = sorted(p for p, value in changes.items() if value is None)
        journal = None
        if removed or wipe:
            journal = shared_changes.record_removal(
                self.directory, self.data_path.name,
                {"delete": removed, "wipe": "delete" if wipe else None}, at)
        self._queue().add(operation, self.commit, at=at, journal=journal)

    def resume_pending(self):
        """Write, in the background, removals an earlier run could not."""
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
                operations.append(write_behind.Pending(operation, time.time()))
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
                    shared_changes.forget_removal(one.journal)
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


#: Keys only message translation uses: Grok's and the translation services'
#: (core/text_translation/services.py). An older build reading this vault
#: ignores names it does not know.
TRANSLATION_ONLY_PROVIDERS = frozenset(("grok", "deepl", "google_cloud", "microsoft"))


def store_for_translation(shared_store, provider):
    if CredentialStore._accepts(provider):
        return shared_store
    return TranslationCredentialStore(shared_store.directory)


def apply_with_translation(shared_store, changes, *, reset=False):
    """Write staged keys, each to its vault: the AI providers' keys to the
    store older builds read, Grok's and custom endpoints' keys to the
    translation store (an older build would read them as a damaged store).
    A reset empties both."""
    shared = {provider: key for provider, key in changes.items() if CredentialStore._accepts(provider)}
    extra = {provider: key for provider, key in changes.items() if provider not in shared}
    if shared or reset:
        shared_store.apply(shared, reset=reset)
    if extra or reset:
        translation = TranslationCredentialStore(shared_store.directory)
        if extra:
            translation.apply(extra, reset=reset)
        else:
            # Always: asking first whether there is anything to discard can
            # miss a key another thread is writing at that moment.
            translation.reset()
