"""Installing an update ends every account: the questions an Exit asks come first.

The same questions and the same settings as Exit (main_window/close_action.py,
main_window/exit_other_accounts.py, docs/reference/exit-with-recording.md),
asked with the package downloaded and checked and nothing closed yet: a download
takes minutes, and what matters is what is being recorded when the accounts are
about to end. The answer "keep it" cancels the install, not the update: the
package waits in Help > "Install downloaded update" (pending_install.py).

Unlike an Exit, an install can still fail after the answer, so nothing is
discarded here: the caller does it once the installer is running.

Windows asks from the progress dialog's worker (may_end_accounts); the Mac from
Sparkle's choices (macos/winzapp_mac/sparkle_mac.py).
"""

import logging
import threading

import wx

import pending_install
from main_window.close_action import confirm_what_exit_loses
from main_window.exit_other_accounts import ask_about_other_accounts
from main_window.exit_silence import closing
from update_on_exit import update_on_exit_enabled


def ask_before_update(window, done, *, wanted=lambda: True) -> None:
    """GUI thread. Ask about the other accounts, then about this one, only what
    applies; *done* gets True to go on and is called exactly once, maybe later.
    *wanted*: False once the install was given up, and then nothing is asked; nor
    in an app that is already closing. A question that fails is a "keep it"."""
    def own():
        go_on = False
        try:
            go_on = bool(wanted() and not closing(window) and confirm_what_exit_loses(window))
        except Exception:
            logging.exception("Auto-updater: could not ask what the update would end")
        done(go_on)

    if not ask_about_other_accounts(window, own, stay=lambda: done(False), wanted=wanted):
        own()


def may_end_accounts(dialog) -> bool:
    """Worker thread of the progress dialog: whether the accounts may be ended
    now. Waits for the person's answer; the dialog's Cancel gives up as before."""
    if not dialog._relaunch_app:
        return True             # an install on Exit: Exit already asked
    answer, answered = [], threading.Event()

    def done(go_on):
        answer.append(go_on)
        answered.set()
        if go_on:
            # Back on the progress dialog, whose loop goes on: Windows would
            # look for the question's owner, which that dialog keeps disabled.
            try:
                dialog._cancel_btn.SetFocus()
            except RuntimeError:
                pass

    def ask():
        try:
            ask_before_update(dialog._main_window, done,
                              wanted=lambda: not dialog._handoff.cancelled.is_set())
        except Exception:
            logging.exception("Auto-updater: could not ask what the update would end")
            if not answer:
                done(False)

    wx.CallAfter(ask)
    answered.wait()
    return answer[0]


class KeepDeclinedUpdateMixin:
    """UpdateChecker: the install a recording held back."""

    def _keep_declined_update(self, args, extract_dir: str) -> None:
        """Leave the package waiting, as "Install later" does. With "install
        when I exit" on, the next Exit installs it too."""
        logging.info("Auto-updater: %s was not installed because of a recording or unsent "
                     "messages; it stays ready.", args[0])
        slot = ("_staged_update" if update_on_exit_enabled(getattr(self._mw, "settings", None))
                else "_pending_install")
        setattr(self, slot, (args, extract_dir))
        self._background_version = args[0]
        if not closing(self._mw):
            pending_install.said_later(self._mw)
        self._schedule_retry()          # a newer release may replace it
