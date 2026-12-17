"""Keeps the UI thread away from global/app.json while settings are saved.

The shared file is guarded by a cross-process lock whose wait is 10 s, so the
reconciliation with it (SettingsMixin._persist_global_settings()) runs on one
background thread when a save comes from the UI thread. The locks:

- _save_lock: settings.json only; held for one local file write. Never taken
  on the wx thread of a running window.
- _global_lock: one reconciliation at a time; may wait on another process.
  Never taken on the UI thread outside the exit flush.
- _choices_lock: memory only, never held across I/O. Guards the install-wide
  keys of self.settings against a reconciliation pulling over a choice.

See docs/reference/settings-persistence.md.
"""

import contextlib
import copy
import logging
import threading
import time

import wx

from coord_locks import app_settings_lock
from core import write_behind


class GlobalSettingsWriterMixin:

    def _init_settings_write_state(self):
        self._global_lock = threading.Lock()
        self._choices_lock = threading.Lock()
        self._global_worker_lock = threading.Lock()
        self._global_worker = None
        #: A save happened that no reconciliation has picked up yet.
        self._global_sync_owed = False
        #: {key: [time]} chosen by the user and not yet in global/app.json.
        self._pending_global = {}
        #: {key: (value, time)} of changes first seen by a save request.
        self._global_changed_at = {}
        self._settings_flushing = False
        #: The thread running the exit flush, while it does.
        self._settings_flush_thread = None

    def _settings_on_ui_thread(self) -> bool:
        """True where a save must not block: the wx thread of a running app,
        except during the exit flush, which has to finish before the process
        does."""
        return (not self._settings_flushing
                and wx.GetApp() is not None and wx.IsMainThread())

    def _settings_write_may_wait(self) -> bool:
        """True where writing settings.json would freeze the window. Before the
        main loop starts the file is written at once: startup relies on it."""
        return self._settings_on_ui_thread() and write_behind.on_wx_thread()

    def _report_shared_save_failures(self):
        """Say so when a held write of global/app.json or of a key vault fails
        (it is kept and tried again)."""
        def failed():
            wx.CallAfter(self.output, self.i18n.t("settings_shared_save_failed"),
                         interrupt=True)
        write_behind.failure_listener = failed

    def _resume_pending_changes(self):
        """Write what an earlier run chose and could not put in the files."""
        app = getattr(self, "_app_settings", None)
        if app is None:
            return
        from core.ai_credentials import CredentialStore, TranslationCredentialStore
        try:
            app.resume_pending()
            for store in (CredentialStore, TranslationCredentialStore):
                store(app.global_dir).resume_pending()
        except Exception as exc:  # reads apply them either way
            logging.error("[settings] pending changes could not be resumed: %s",
                          type(exc).__name__)

    def _mark_global_choices(self, keys):
        """Keys the user just set in self.settings. Under _choices_lock."""
        if getattr(self, "_app_settings", None) is None:
            return
        for key in keys:
            self._pending_global[key] = [self._choice_time()]  # one object per choice
        self._global_sync_owed = True

    def _sync_global_settings(self):
        """Reconcile with global/app.json: on the writer thread when called
        from the running window, else here (before the main loop too, where
        startup goes on to read what it wrote)."""
        self._note_global_changes()
        if getattr(self, "_settings_flush_thread", None) == threading.get_ident():
            return  # the flush reconciles right after, within its one deadline
        if not self._settings_write_may_wait():
            self._persist_global_settings()
            return
        with self._global_worker_lock:
            if self._global_worker is not None:
                return  # it looks at _global_sync_owed again before leaving
            self._global_worker = threading.Thread(
                target=self._global_sync_loop, daemon=True, name="winzapp-global-settings")
            self._global_worker.start()

    def _note_global_changes(self):
        """Remember when each changed install-wide key was first asked to be
        saved: a write retried after a failure must not pass for a newer one."""
        snapshot = getattr(self, "_global_settings_snapshot", None)
        if not snapshot:
            return
        from app_settings import _GENERAL_GLOBAL, _CONNECTION_GLOBAL
        seen = self.__dict__.setdefault("_global_changed_at", {})
        with self._choices_lock:
            for name, keys in (("general", _GENERAL_GLOBAL), ("connection", _CONNECTION_GLOBAL)):
                section = self.settings.get(name) or {}
                for key in keys:
                    if key not in section or key not in snapshot or section[key] == snapshot[key]:
                        seen.pop(key, None)
                    elif key not in seen or seen[key][0] != section[key]:
                        seen[key] = (copy.deepcopy(section[key]), self._choice_time())

    def _choice_time(self):
        app = getattr(self, "_app_settings", None)
        return app.now() if app is not None else time.time()

    def _keep_unwritten_choices(self):
        """At exit: whatever is chosen here and still not in app.json is written
        down, or the next start would take the old shared value over it."""
        app = getattr(self, "_app_settings", None)
        snapshot = getattr(self, "_global_settings_snapshot", None) or {}
        if app is None:
            return
        from app_settings import _GENERAL_GLOBAL, _CONNECTION_GLOBAL, _SECTION_GLOBAL
        try:
            chosen = dict(self._pending_global)
            for section, keys in (
                    (self.settings.get("general") or {}, _GENERAL_GLOBAL),
                    (self.settings.get("connection") or {}, _CONNECTION_GLOBAL),
                    (self._shared_shortcut_mirror() if snapshot else {}, _SECTION_GLOBAL)):
                for key in keys:
                    if key in section and (key in chosen or (
                            key in snapshot and section[key] != snapshot[key])):
                        try:  # one that fails must not cost the others
                            app.keep(key, section[key],
                                     self._global_chosen_at(key, section[key], chosen))
                        except Exception as exc:
                            logging.error("[settings] a choice could not be kept for "
                                          "the next start: %s", type(exc).__name__)
        except Exception as exc:
            logging.error("[settings] choices could not be kept for the next start: %s",
                          type(exc).__name__)

    def _global_chosen_at(self, key, value, chosen):
        """When the person chose *value* for *key*; None means just now."""
        if key in chosen:
            return chosen[key][0]
        seen = getattr(self, "_global_changed_at", {}).get(key)
        return seen[1] if seen is not None and seen[0] == value else None

    def _global_sync_loop(self):
        while True:
            with self._global_worker_lock:
                if not self._global_sync_owed:
                    self._global_worker = None
                    return
                # A failed reconciliation is not retried here: the next save
                # or the exit flush does it.
                self._global_sync_owed = False
            try:
                self._persist_global_settings()
            except Exception:
                logging.exception("[settings] the global settings writer failed")

    def _flush_global_settings(self):
        """Finish, on this thread, whatever the shared files are still owed:
        the reconciliation and the held writes, with one wait for all of them
        (write_behind.EXIT_FLUSH_SECONDS), not one each."""
        self._note_global_changes()  # drops the ones already written
        # A reconciliation that failed leaves nothing owed, only the change.
        owed = bool(self._global_sync_owed or self._pending_global
                    or getattr(self, "_global_changed_at", None)
                    or self._global_worker is not None or self._global_lock.locked())
        if not owed and not write_behind.anything_held():
            return
        deadline = time.monotonic() + write_behind.EXIT_FLUSH_SECONDS
        self._global_sync_owed = False  # this thread does it, not the writer

        def left():
            return max(0.0, deadline - time.monotonic())

        # _global_lock first and then the file lock, as every reconciliation
        # takes them, and both held until the end: the other order could leave
        # this thread waiting out another one's whole lock timeout.
        if not self._global_lock.acquire(timeout=left()):
            logging.error("[settings] the shared settings were still being written at exit")
            self._keep_unwritten_choices()
            return
        pulled = None
        try:
            app = getattr(self, "_app_settings", None)
            # Held around everything below, which then enters it again without
            # waiting; app.json and the key vaults share it.
            lock = (app_settings_lock(app.global_dir, timeout=left())
                    if app is not None else contextlib.nullcontext())
            with lock:
                if owed:
                    pulled = self._reconcile_global_settings(())
                write_behind.flush_all(deadline)
        except Exception as exc:
            logging.error("[settings] the shared settings were left unwritten at exit: %s",
                          type(exc).__name__)
        finally:
            if owed:
                self._keep_unwritten_choices()  # nothing to do after a good write
            self._global_lock.release()
        if pulled:
            wx.CallAfter(self._apply_pulled_global_settings, pulled)
