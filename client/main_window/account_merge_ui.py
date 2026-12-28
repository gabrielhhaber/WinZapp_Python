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
from core.ordered_db_writes import finish_leftovers_before_adding_history


class AccountMergeMixin:

    def _merge_other_copy_at_startup(self):
        """Never raises: a failed merge must not stop the account from opening."""
        try:
            own = data_path()
            plan = merge.startup_plan(own)
            if not plan:
                return
            t = self.i18n.t
            if plan[0] == "blocked":
                wx.MessageBox(t("account_merge_other_running"), "WinZapp",
                              wx.OK | wx.ICON_WARNING)
                return
            if plan[0] == "offer" and wx.MessageBox(
                    t("account_merge_offer").format(count=plan[2]), "WinZapp",
                    wx.YES_NO | wx.ICON_QUESTION) != wx.YES:
                return
            if plan[0] == "merge":
                merge.clear_pending(own)
            self._run_account_merge(own, plan[1])
        except Exception:
            logging.exception("[account-merge] the startup merge failed")

    def _run_account_merge(self, own, source):
        t = self.i18n.t
        try:
            counts = merge.merge_account_data(
                source, own, lambda: finish_leftovers_before_adding_history(self))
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
        # The copy may predate #1039: the startup repair of misfiled group
        # messages runs again this launch (core/misfiled_group_repair.py).
        self._account_merged_this_start = True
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
        if (not source or merge.copy_root(source) is None
                or merge.check_source(source, own)):
            wx.MessageBox(t("account_merge_not_a_copy"), "WinZapp", wx.OK | wx.ICON_WARNING)
            return
        merge.request_merge(own, source)
        answer = wx.MessageBox(t("account_merge_restart"), "WinZapp",
                               wx.YES_NO | wx.ICON_QUESTION)
        if answer == wx.YES:
            self.real_exit()
