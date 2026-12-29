"""What closing the window (X, Alt+F4) does: the "close_action" setting.

"background" hides WinZapp to the tray and keeps it running, "exit" quits and
"ask" asks each time. The setting replaced the older on/off "background_on_close"
(issue 1070): until a person picks one here, the old value decides.
"""
import logging

import wx

from core.dialog_foreground import bring_open_question_to_front, choice_box, parent_is_hidden
from core.ordered_dispatch import voice_dispatcher
from core.recording_state import recording_panels
from ui.dialogs.checkbox_confirm import confirm_with_checkbox
from ui.dialogs.confirmation_prefs import (
    CONFIRM_EXIT_RECORDING, confirmation_enabled, disable_confirmation,
)

CLOSE_ACTIONS = ("background", "exit", "ask")


def resolve_close_action(general: dict) -> str:
    """The stored choice, or the one the old on/off setting stands for."""
    stored = general.get("close_action")
    if stored in CLOSE_ACTIONS:
        return stored
    return "background" if general.get("background_on_close", True) else "exit"


def close_decision(action: str, has_tray_icon: bool) -> str:
    """"hide", "exit" or "ask". Without a tray icon there is nothing to bring a
    hidden window back, so closing always exits."""
    if not has_tray_icon:
        return "exit"
    return {"background": "hide", "ask": "ask"}.get(action, "exit")


def unsent_message_count(message_queue) -> int:
    """How many messages the send queue still holds, in memory only.

    pending_count() includes the one a worker is sending until its outcome is
    known. None, or a queue that cannot answer, counts as nothing: a question
    that cannot be answered must never stop a person from quitting.
    """
    if message_queue is None:
        return 0
    try:
        return max(0, int(message_queue.pending_count()))
    except Exception:
        return 0


def messages_that_would_be_lost(window) -> int:
    """The send queue, plus the voice messages already sent but still being
    prepared (noise reduction, encoding): they reach the queue only after that."""
    return (unsent_message_count(getattr(window, "message_queue", None))
            + unsent_message_count(voice_dispatcher))


def discard_recordings(panels) -> None:
    """Stop the recordings and remove what they left (never sends anything).
    Each panel is dealt with alone: a failure in one leaves the others done."""
    for panel in panels:
        for name in ("_cancel_active_recording", "_stop_recorded_audio_preview",
                     "_cleanup_recorded_audio_temp_file"):
            step = getattr(panel, name, None)
            if callable(step):
                try:
                    step()
                except Exception:
                    logging.warning("[exit] discarding the recording: %s failed", name, exc_info=True)


def _ask(window, message, title, yes_label, no_label) -> bool:
    """A warning with the default (and Escape) on the second button; True when
    the first was chosen."""
    # Exit from the tray: the window still reports IsShown() (hidden with
    # SW_HIDE), and a plain dialog it owns opens unseen and unannounced.
    if parent_is_hidden(window):
        return choice_box(
            window, message, title, yes_label, no_label,
            announce=lambda: window.output(message, interrupt=True))
    dialog = wx.MessageDialog(
        window, message, title, wx.OK | wx.CANCEL | wx.CANCEL_DEFAULT | wx.ICON_WARNING)
    dialog.SetOKCancelLabels(yes_label, no_label)
    try:
        answer = dialog.ShowModal()
    finally:
        dialog.Destroy()
    return answer == wx.ID_OK


def repeat_open_question(window) -> bool:
    """With an exit question already open: bring it to the front, repeat it
    aloud and answer True. False when none is open."""
    open_question = getattr(window, "_exit_question_open", None)
    if not open_question:
        return False
    # Speech alone can be muted ("silence while recording"), and the question
    # may be behind another program: raised, the screen reader reads it.
    try:
        bring_open_question_to_front(window)
    except Exception:
        logging.warning("[exit] the open question could not be brought forward", exc_info=True)
    window.output(open_question, interrupt=True)
    return True


def ask_exit_question(window, message, title, yes_label, no_label, *, setting=None) -> bool:
    """One question about what the exit would lose; True to go on exiting.

    *setting* (a user_interface key) gives it a "don't show again" box, which
    clears that key only together with the first button; Settings > Interface >
    Confirmations is the way back. While it is open, repeat_open_question()
    knows it."""
    window._exit_question_open = message
    try:
        if setting is None:
            return _ask(window, message, title, yes_label, no_label)
        confirmed, dont_ask_again = confirm_with_checkbox(
            window, message, title, window.i18n.t("mark_all_read_dont_show_again"),
            yes_label=yes_label, no_label=no_label, checked=False, default_yes=False,
            announce=lambda: window.output(message, interrupt=True))
        if confirmed and dont_ask_again:
            disable_confirmation(window, setting)
        return confirmed
    finally:
        window._exit_question_open = None


def confirm_exit_with_unsent(window) -> bool:
    """True when WinZapp may exit; asks first if something would be lost: a
    voice message being recorded, then messages waiting to be sent.

    Only for an exit the person asked for (the window's close with "exit", the
    Exit menu and tray item, closing the current account), never for the
    Windows session ending (no dialog may hold a logoff: the recording is lost
    there, as it always was) or a quit WinZapp decides itself. The default
    button, and Escape, keep WinZapp open. A recording is discarded only once
    every question has been answered "exit": cancelling the second dialog
    leaves it untouched and recording. What is being recorded is looked at again
    after each question, since a shortcut can start or end one while it is open:
    a recording nobody was asked about is asked about, and what is discarded is
    what is recording at the end. While a question is open, asking to exit again
    (the tray menu) brings it to the front, repeats it aloud and changes nothing. This is the last thing
    a caller asks: after True the exit cannot be called off.

    With the question about a recording turned off (confirm_exit_recording), a
    recording is discarded without one.
    """
    if not confirm_what_exit_loses(window):
        return False
    discard_recordings(recording_panels(window))
    return True


def confirm_what_exit_loses(window) -> bool:
    """The questions of confirm_exit_with_unsent() alone: nothing is discarded.
    For an exit that may still not happen (installing an update,
    update_questions.py)."""
    return not repeat_open_question(window) and _nothing_left_to_lose(window)


def _nothing_left_to_lose(window) -> bool:
    """Ask about each thing the exit would lose, until every one is answered."""
    asked_recordings, asked_unsent = set(), False
    while True:
        # The token changes with each recording of a panel.
        recording = {(id(panel), getattr(panel, "_recording_open_token", 0))
                     for panel in recording_panels(window)}
        if recording - asked_recordings and confirmation_enabled(window, CONFIRM_EXIT_RECORDING):
            asked_recordings |= recording
            t = window.i18n.t
            if not ask_exit_question(
                    window, t("exit_recording_message"), t("exit_recording_title"),
                    t("exit_recording_discard"), t("cancel"), setting=CONFIRM_EXIT_RECORDING):
                return False
            continue
        count = 0 if asked_unsent else messages_that_would_be_lost(window)
        if count > 0:
            asked_unsent = True
            t = window.i18n.t
            if not ask_exit_question(
                    window, t("exit_unsent_message").format(count=count), t("exit_unsent_title"),
                    t("exit_unsent_exit"), t("exit_unsent_keep")):
                return False
            continue
        return True


def ask_close_action(window) -> str:
    """Ask what to do: "hide", "exit" or "cancel" (Escape keeps the window)."""
    t = window.i18n.t
    dialog = wx.MessageDialog(
        window, t("close_ask_message"), t("close_ask_title"),
        wx.YES_NO | wx.CANCEL | wx.YES_DEFAULT | wx.ICON_QUESTION)
    dialog.SetYesNoCancelLabels(
        t("close_ask_hide"), t("close_ask_exit"), t("cancel"))
    try:
        answer = dialog.ShowModal()
    finally:
        dialog.Destroy()
    return {wx.ID_YES: "hide", wx.ID_NO: "exit"}.get(answer, "cancel")
