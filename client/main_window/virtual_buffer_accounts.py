"""VirtualBufferAccountsMixin — part of MainWindow (see main_window/__init__.py).

The virtual buffer with several accounts open (issue #1037). Each account is
its own process, and Windows gives a key combination to one process at a
time, so one account holds the virtual buffer's keys and the others hold none
(a process that only waited for a key would take it whenever the holder
refreshes its registration). Which one is written in a file of the shared
folder (``core/virtual_buffer_accounts.py``):

* an account that turns the buffer on (at startup or in Settings) takes the
  keys unless another running account holds them;
* the Accounts buffer lists the running accounts with the buffer on, when
  there are two or more. Leaving it for Chats or Messages with its cursor on
  another account hands that account the keys over IPC; it lands on that
  buffer and says its name with it. No separate "switch account" key;
* an account that closes, or turns the buffer off, hands the keys to the
  first other account that takes them, silently.

With one account (no shared folder) nothing here applies: the account holds
the keys.

Which keys: those of the install while Settings > Shortcuts' "use the same
shortcuts in every account" box is checked, this account's own otherwise
(``core/virtual_buffer_accounts.py``). A change to the install's keys made in
one account reaches the others over IPC, and the holder registers them again.
"""

import logging
import os
import threading

import wx

from app_settings import UI_LOCK_TIMEOUT
from core import virtual_buffer_accounts as vba


def _own_identity():
    """``(pid, start time)`` of this process, as the runtime leases record it."""
    import update_coord
    return update_coord._resolve_identity(None, None)


def _holder_alive(pid, create_time) -> bool:
    import update_coord
    return update_coord.lease_alive(pid, create_time)


class _AccountsCursor:
    """The Accounts buffer has no list on screen. Its cursor is an account id
    on the window; this gives it the few list calls the buffer makes."""

    def __init__(self, window):
        self._window = window

    def _ids(self):
        return [account_id for account_id, _name in self._window._virtual_buffer_account_items]

    def GetItemCount(self):
        return len(self._ids())

    def GetFocusedItem(self):
        ids = self._ids()
        cursor = getattr(self._window, "_virtual_buffer_account_cursor", None)
        if cursor not in ids:
            cursor = self._window.account_id
        return ids.index(cursor) if cursor in ids else (0 if ids else -1)

    def Focus(self, row):
        ids = self._ids()
        if 0 <= row < len(ids):
            self._window._virtual_buffer_account_cursor = ids[row]

    def Select(self, row, select=True):
        pass

    def EnsureVisible(self, row):
        pass


class VirtualBufferAccountsMixin:
    # ── Which keys ───────────────────────────────────────────────────────────

    def _virtual_buffer_shares_keys(self) -> bool:
        from core.shared_shortcuts import shares_by_default
        return (getattr(self, "_app_settings", None) is not None
                and shares_by_default(getattr(self, "settings", {})))

    def _virtual_buffer_install_keys(self, wait=True):
        """The install's keys as stored in app.json, read fresh (another
        account may have changed them). *wait*: on the wx thread, for the
        lock's few milliseconds; the IPC thread answers within 1 s and takes
        the last value read instead while another process writes. None when
        app.json is there and unreadable, or was never read."""
        from coord_locks import LockTimeout
        app = self._app_settings
        try:
            value = (app.get_strict(vba.INSTALL_KEY) if wait
                     else app.get_snapshot(vba.INSTALL_KEY, strict=True))
        except LockTimeout:
            if wait:
                logging.warning("[virtual_buffer] the install's keys stayed locked")
            return getattr(self, "_virtual_buffer_install_cache", None)
        except Exception:
            logging.exception("[virtual_buffer] could not read the install's keys")
            return None
        self._virtual_buffer_install_cache = value
        return value

    def _virtual_buffer_key_settings(self, shared=None, wait=True) -> dict:
        """settings["general"] with the buffer keys this account answers to
        (*shared*: as if the check box were so). Never raises."""
        general = getattr(self, "settings", {}).get("general", {})
        if shared is None:
            shared = self._virtual_buffer_shares_keys()
        if not shared or getattr(self, "_app_settings", None) is None:
            return general
        install = self._virtual_buffer_install_keys(wait)
        if install is None:
            return general     # unreadable: this account's own is the best guess
        return vba.effective_general(general, install, True)

    def save_virtual_buffer_keys(self, changed: dict, shared_before: bool) -> bool:
        """Settings > Shortcuts' OK, or an imported file: *changed* ({setting
        key: {"vk", "mod"}}) to the home the check box names, and every other
        running account told when the install's changed. False, said to the
        user, when the install's could not be read or written (nothing was
        saved)."""
        general = self.settings.setdefault("general", {})
        shared_after = self._virtual_buffer_shares_keys()
        shared_before = shared_before and getattr(self, "_app_settings", None) is not None
        install = {}
        if shared_before and not shared_after:
            install = self._virtual_buffer_install_keys()
            if install is None:
                self._virtual_buffer_save_failed()
                return False
        to_install, to_own = vba.route_keys(changed, install, shared_before, shared_after)
        if to_install:
            try:
                self._virtual_buffer_install_cache = self._app_settings.update(
                    vba.INSTALL_KEY,
                    lambda current: {**(current if isinstance(current, dict) else {}),
                                     **to_install},
                    timeout=UI_LOCK_TIMEOUT,
                    # The others read the file: told once it holds the keys.
                    on_done=self._virtual_buffer_tell_others)
            except Exception:
                logging.exception("[virtual_buffer] could not save the install's keys")
                self._virtual_buffer_save_failed()
                return False
        general.update(to_own)
        return True

    def _virtual_buffer_save_failed(self):
        try:
            self.output(self.i18n.t("shortcuts_shared_save_failed"), interrupt=True)
        except Exception:
            logging.exception("[virtual_buffer] could not say the save failed")

    def _virtual_buffer_import_view(self) -> dict:
        """What an imported file is merged into: this account's settings with
        the buffer keys it answers to, so a clash is checked against those."""
        return {**self.settings, "general": self._virtual_buffer_key_settings()}

    def _split_imported_virtual_buffer_keys(self, merged: dict) -> dict:
        """*merged* (from _virtual_buffer_import_view) back to this account's
        own buffer keys; returns the keys it answers to after the import,
        which _route_imported_virtual_buffer_keys sends to their home."""
        from core.virtual_buffer import HOTKEY_SETTING_KEYS
        merged_general = merged.get("general")
        if not isinstance(merged_general, dict):
            return {}
        own = self.settings.get("general", {})
        answered = {}
        for key in HOTKEY_SETTING_KEYS:
            if key in merged_general:
                answered[key] = merged_general.pop(key)
            if key in own:
                merged_general[key] = own[key]
        return answered

    def _route_imported_virtual_buffer_keys(self, incoming: dict, ignored, shared_before: bool,
                                            answered: dict):
        """An imported settings file, already merged: the buffer keys it set
        (*answered*, from _split_imported_virtual_buffer_keys) go where the
        check box (maybe imported too) says."""
        imported = incoming.get("general")
        keys = {k: v for k, v in answered.items()
                if isinstance(imported, dict) and k in imported
                and f"general.{k}" not in ignored}
        if keys or shared_before != self._virtual_buffer_shares_keys():
            self.save_virtual_buffer_keys(keys, shared_before)

    def _virtual_buffer_tell_others(self):
        """The install's keys changed here: every other running account
        syncs again. The holder registers the new keys; one with the buffer
        on and no key bound until now may claim them; the rest change
        nothing. This account syncs in its own settings apply."""
        if not self._virtual_buffer_multi_account():
            return
        global_dir = self.global_dir

        def _worker():
            import ipc
            try:
                accounts = self._other_running_account_ids()
            except Exception:
                logging.exception("[virtual_buffer] could not list the running accounts")
                return
            for account_id in accounts:
                try:
                    ipc.request_virtual_buffer_resync(global_dir, account_id)
                except Exception:
                    logging.exception("[virtual_buffer] telling another account failed")

        threading.Thread(target=_worker, daemon=True, name="winzapp-vbuffer-resync").start()

    def _ipc_virtual_buffer_resync(self):
        """Another account changed the install's keys (IPC thread)."""
        wx.CallAfter(self._sync_virtual_buffer_hotkeys)

    def _virtual_buffer_multi_account(self) -> bool:
        return bool(getattr(self, "global_dir", None) and getattr(self, "account_id", None))

    def _virtual_buffer_holds_keys(self) -> bool:
        if not self._virtual_buffer_multi_account():
            return True
        return bool(getattr(self, "_virtual_buffer_owner", False))

    # ── Who holds the keys ───────────────────────────────────────────────────

    def _virtual_buffer_settle_keys(self) -> bool:
        """Before a sync: take the keys when this account wants them and no
        other running account holds them. True when this account just let go
        of keys it held (buffer off, no key bound any more, closing), which
        the caller then offers to the others."""
        if not self._virtual_buffer_multi_account():
            return False
        held = bool(getattr(self, "_virtual_buffer_owner", False))
        wanted = bool(self._virtual_buffer_bound_keys())
        if held and not wanted:
            self._virtual_buffer_owner = False
            return True
        if wanted and not held and not getattr(self, "_virtual_buffer_handing_off", False):
            try:
                self._virtual_buffer_owner = vba.claim_keys(
                    self.global_dir, self.account_id, _own_identity(), _holder_alive)
            except Exception:
                logging.exception("[virtual_buffer] could not claim the keys")
        return False

    def _virtual_buffer_offer_keys(self, buffer=None, accounts=None) -> bool:
        """Give the keys to the first of *accounts* (default: every other
        running account) that takes them; this process has already let go.
        Blocks on IPC: never on the wx thread, except at shutdown."""
        vba.release_keys(self.global_dir, self.account_id)
        import ipc
        if accounts is None:
            accounts = self._other_running_account_ids()
        for account_id in accounts:
            try:
                if ipc.request_virtual_buffer_take(self.global_dir, account_id, buffer):
                    logging.info("[virtual_buffer] keys handed to account %s", account_id)
                    return True
            except Exception:
                logging.exception("[virtual_buffer] handing the keys over failed")
        return False

    def _virtual_buffer_offer_keys_in_background(self):
        def _worker():
            try:
                self._virtual_buffer_offer_keys()
            except Exception:
                logging.exception("[virtual_buffer] offering the keys failed")

        threading.Thread(target=_worker, daemon=True, name="winzapp-vbuffer-offer").start()

    def _virtual_buffer_pass_keys_on_exit(self):
        """Shutdown, after this process's keys are released: another account
        with the buffer on takes them, so they keep working."""
        if not (self._virtual_buffer_multi_account()
                and getattr(self, "_virtual_buffer_owner", False)):
            return
        self._virtual_buffer_owner = False
        try:
            self._virtual_buffer_offer_keys()
        except Exception:
            logging.exception("[virtual_buffer] passing the keys on at exit failed")

    # ── The Accounts buffer ──────────────────────────────────────────────────

    def _virtual_buffer_refresh_accounts(self):
        """Read the Accounts buffer's items again (once per key press):
        running accounts whose saved settings turn the buffer on. Fewer than
        two items hide the buffer."""
        items = []
        if self._virtual_buffer_multi_account() and getattr(self, "registry", None):
            try:
                enabled = [
                    a for a in self._other_running_account_ids()
                    if vba.settings_enable_buffer(
                        os.path.join(self.registry.data_dir_for(a), "settings.json"))]
                if enabled:
                    items = vba.buffer_accounts(
                        self.registry.list_paired(), self.account_id, enabled)
            except Exception:
                logging.exception("[virtual_buffer] could not list the accounts")
        self._virtual_buffer_account_items = items if len(items) >= 2 else []

    def _virtual_buffer_accounts_cursor(self):
        return _AccountsCursor(self)

    def _virtual_buffer_hand_off(self, target: str) -> bool:
        """Leaving Accounts for *target*: when the cursor is on another
        account, let go of the keys and hand them to it. False (nothing done)
        when the cursor is on this account."""
        cursor = self._virtual_buffer_accounts_cursor()
        row = cursor.GetFocusedItem()
        items = self._virtual_buffer_account_items
        if not (0 <= row < len(items)) or items[row][0] == self.account_id:
            return False
        account_id, name = items[row]
        self._virtual_buffer_owner = False
        self._virtual_buffer_handing_off = True
        self._sync_virtual_buffer_hotkeys()  # the keys are free once this returns

        def _worker():
            taken = False
            try:
                taken = self._virtual_buffer_offer_keys(target, [account_id])
            except Exception:
                logging.exception("[virtual_buffer] handing the keys over failed")
            wx.CallAfter(self._virtual_buffer_handed_off, taken, name)

        threading.Thread(target=_worker, daemon=True, name="winzapp-vbuffer-handoff").start()
        return True

    def _virtual_buffer_handed_off(self, taken: bool, name: str):
        self._virtual_buffer_handing_off = False
        if taken:
            return  # the other account says where the user is
        self._sync_virtual_buffer_hotkeys()  # this account takes its keys back
        self._virtual_buffer_speak(
            self.i18n.t("virtual_buffer_account_unavailable").format(account=name))

    def _ipc_virtual_buffer_take(self, buffer) -> bool:
        """Another account hands its keys over. Runs on the IPC thread: the
        answer is given now, the keys are registered on the wx thread."""
        if not self._virtual_buffer_multi_account() or not self._virtual_buffer_bound_keys(wait=False):
            return False
        try:
            vba.take_keys(self.global_dir, self.account_id, _own_identity())
        except Exception:
            logging.exception("[virtual_buffer] could not record the keys as taken")
            return False
        wx.CallAfter(self._virtual_buffer_took_keys, buffer)
        return True

    def _virtual_buffer_took_keys(self, buffer):
        self._virtual_buffer_owner = True
        self._virtual_buffer_account_cursor = self.account_id
        self._sync_virtual_buffer_hotkeys()
        if buffer is None or not self._virtual_buffer_holds_keys():
            return  # silent, or closing / turned off since it said yes
        self._virtual_buffer_answering = True
        try:
            self._virtual_buffer_refresh_accounts()
            self._virtual_buffer_active = buffer
            self._virtual_buffer_enter(buffer, prefix=getattr(self, "account_name", ""))
        except Exception:
            logging.exception("[virtual_buffer] landing on the %s buffer failed", buffer)
        finally:
            self._virtual_buffer_answering = False
