"""Exit closes every account: is one of the others recording a voice message?

Each account is its own process, so the one where Exit was chosen asks the
others (ipc.request_recording) and puts one question for all of them, before
its own (close_action.py). The rule of what counts as recording is theirs:
core/recording_state.py. docs/reference/exit-with-recording.md.

Asking takes the lock of the accounts' leases (LEASE_SECONDS at most, a frozen
process may hold it) and a pipe per account, up to QUERY_SECONDS when one does
not answer, so it runs on a worker thread and the exit goes on from wx.CallAfter.
An account that does not answer (still starting, already closing, a version
without the command) counts as not recording: a question without an answer never
holds an exit.
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

import wx

from main_window.close_action import ask_exit_question, repeat_open_question
from ui.dialogs.confirmation_prefs import CONFIRM_EXIT_OTHER_RECORDING, confirmation_enabled

#: A running account answers in milliseconds; this is what one that hangs costs.
QUERY_SECONDS = 1.5
#: The most the list of running accounts may cost: the person is waiting, and
#: nothing is spoken meanwhile.
LEASE_SECONDS = 1.0
#: Accounts asked at the same time.
MAX_QUERIES = 8


def accounts_recording(window) -> list:
    """The ids of the other running accounts that are recording. Blocks: never
    on the GUI thread."""
    import ipc
    others = list(window._other_running_account_ids(lock_timeout=LEASE_SECONDS))
    if not others:
        return []
    with ThreadPoolExecutor(max_workers=min(MAX_QUERIES, len(others)),
                            thread_name_prefix="exit-ask-recording") as pool:
        answers = list(pool.map(
            lambda other: ipc.request_recording(window.global_dir, other, timeout=QUERY_SECONDS),
            others))
    return [other for other, recording in zip(others, answers) if recording]


def account_names(window, account_ids) -> str:
    """The names of *account_ids* as the Accounts menu shows them, in its order."""
    from account_ui import account_display_name
    return ", ".join(account_display_name(account, window.i18n)
                     for account in window.registry.list() if account.get("id") in account_ids)


def ask_about_other_accounts(window, go_on) -> bool:
    """False when there is nothing to look up and the caller goes on by itself.
    True when this took over: *go_on* runs later, on the GUI thread, unless the
    person keeps WinZapp open.

    A second Exit meanwhile starts nothing: it repeats the open question, or is
    dropped while the accounts are still being asked."""
    if not (getattr(window, "global_dir", None) and getattr(window, "account_id", None)):
        return False
    if not confirmation_enabled(window, CONFIRM_EXIT_OTHER_RECORDING):
        return False
    if not repeat_open_question(window) and not vars(window).get("_exit_lookup_running"):
        _look_up(window, go_on, frozenset())
    return True


def _look_up(window, go_on, asked) -> None:
    window._exit_lookup_running = True

    def _work():
        found, names = [], ""
        try:
            found = [a for a in accounts_recording(window) if a not in asked]
            names = account_names(window, found) if found else ""
        except Exception as exc:
            logging.warning("[exit] could not ask the other accounts: %s", type(exc).__name__)
        wx.CallAfter(_answered, window, go_on, asked, found, names)

    threading.Thread(target=_work, daemon=True, name="exit-other-recordings").start()


def _answered(window, go_on, asked, found, names) -> None:
    """Back on the GUI thread with what the other accounts said."""
    window._exit_lookup_running = False
    if vars(window).get("_exit_requested"):
        return                  # the exit was decided meanwhile, by another way
    if not found:
        go_on()
        return
    if repeat_open_question(window):
        return                  # the window's own close asked something meanwhile
    t = window.i18n.t
    if not ask_exit_question(
            window, t("exit_other_recording_message").format(accounts=names),
            t("exit_recording_title"), t("exit_recording_discard"), t("cancel"),
            setting=CONFIRM_EXIT_OTHER_RECORDING):
        return
    if not confirmation_enabled(window, CONFIRM_EXIT_OTHER_RECORDING):
        go_on()                 # "don't show again": nor for one started meanwhile
        return
    # Another account may have started recording while the question was open.
    _look_up(window, go_on, asked | set(found))
