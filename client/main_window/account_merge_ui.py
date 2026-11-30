"""Merging the messages of another copy of this account (issue #984).

The work is core/account_merge.py; this module asks and tells:

* **At startup, before the database is opened** (``_merge_other_copy_at_startup``,
  called by ``prepare_sync``): a merge the user asked for with the File menu is
  carried out, and a portable that was copied from an installed WinZapp offers
  to merge when that installed copy has messages it lacks.
* **File > Merge messages from another copy...** asks for the other copy's
  folder and leaves the request for the next start: the database is open now,
  and a merge on files must not race it.
"""

import logging
import os

import wx

from app_paths import data_path
from core import account_merge as merge


def copy_root(source_dir):
    """The folder of the WinZapp that owns *source_dir* (``<root>/data/accounts/<id>``)
    or None when the folder is not laid out that way."""
    accounts = os.path.dirname(source_dir)
    data = os.path.dirname(accounts)
    if os.path.basename(accounts) == "accounts" and os.path.basename(data) == "data":
        return os.path.dirname(data)
    return None


def other_copy_running(source_dir, is_alive=None):
    """Whether a WinZapp of the other copy is open (its database is in use)."""
    root = copy_root(source_dir)
    if not root:
        return False
    try:
        import installed_account_copy as installed
        if is_alive is None:
            from update_coord import lease_alive as is_alive
        return installed.installed_running(root, is_alive)
    except Exception:
        logging.exception("[account-merge] could not tell whether the other copy is open")
        return True


class AccountMergeMixin:

    def _merge_other_copy_at_startup(self):
        """Never raises: a failed merge must not stop the account from opening."""
        try:
            own = data_path()
            source = merge.pending_source(own)
            if source:
                merge.clear_pending(own)
                self._run_account_merge(own, source)
                return
            source, offered = merge.origin(own)
            if not source or merge.source_signature(source) == offered:
                return
            missing = merge.count_missing(source, own)
            merge.mark_offered(own, source)
            if not missing or other_copy_running(source):
                return
            t = self.i18n.t
            answer = wx.MessageBox(t("account_merge_offer").format(count=missing),
                                   "WinZapp", wx.YES_NO | wx.ICON_QUESTION)
            if answer == wx.YES:
                self._run_account_merge(own, source)
        except Exception:
            logging.exception("[account-merge] the startup merge failed")

    def _run_account_merge(self, own, source):
        t = self.i18n.t
        if other_copy_running(source):
            wx.MessageBox(t("account_merge_other_running"), "WinZapp", wx.OK | wx.ICON_WARNING)
            return
        try:
            counts = merge.merge_account_data(source, own)
        except merge.MergeError as error:
            logging.warning("[account-merge] refused: %s", error.code)
            wx.MessageBox(t("account_merge_not_a_copy"), "WinZapp", wx.OK | wx.ICON_WARNING)
            return
        except Exception:
            logging.exception("[account-merge] failed")
            wx.MessageBox(t("account_merge_failed"), "WinZapp", wx.OK | wx.ICON_ERROR)
            return
        logging.info("[account-merge] added %d messages, %d chats, %d files",
                     counts["messages"], counts["chats"], counts["files"])
        wx.MessageBox(t("account_merge_done").format(**counts), "WinZapp",
                      wx.OK | wx.ICON_INFORMATION)

    def _on_merge_account_copy(self, event=None):
        t = self.i18n.t
        dlg = wx.DirDialog(self, t("account_merge_pick_folder"),
                           style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            chosen = dlg.GetPath()
        finally:
            dlg.Destroy()
        own = data_path()
        source = merge.resolve_source_dir(chosen, os.path.basename(os.path.normpath(own)))
        if not source or merge.check_source(source, own):
            wx.MessageBox(t("account_merge_not_a_copy"), "WinZapp", wx.OK | wx.ICON_WARNING)
            return
        merge.request_merge(own, source)
        answer = wx.MessageBox(t("account_merge_restart"), "WinZapp",
                               wx.YES_NO | wx.ICON_QUESTION)
        if answer == wx.YES:
            self.real_exit()
