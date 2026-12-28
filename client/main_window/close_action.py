"""What closing the window (X, Alt+F4) does: the "close_action" setting.

"background" hides WinZapp to the tray and keeps it running, "exit" quits and
"ask" asks each time. The setting replaced the older on/off "background_on_close"
(issue 1070): until a person picks one here, the old value decides.
"""
import wx

from core.dialog_foreground import choice_box, parent_is_hidden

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


_PANELS = ("conversations_panel", "archived_conversations_panel", "locked_conversations_panel")


def recording_panels(window) -> list:
    """The conversation panels with a voice message being recorded (also paused,
    one still opening its microphone, or a system-audio recording). A panel that
    cannot answer counts as not recording: a question that cannot be answered
    must never stop a person from quitting."""
    found = []
    for name in _PANELS:
        panel = getattr(window, name, None)
        if panel is None:
            continue
        try:
            session = getattr(panel, "_system_audio_session", None)
            if (getattr(panel, "_is_recording", False) is True
                    or getattr(panel, "_recording_starting", False) is True
                    or (isinstance(session, dict) and not session.get("stopped"))):
                found.append(panel)
        except Exception:
            continue
    return found


def discard_recordings(panels) -> None:
    """Stop the recordings and remove what they left (never sends anything).
    Each panel is dealt with alone: a failure in one leaves the others done."""
    import logging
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


def confirm_exit_with_unsent(window, *, discard: bool = True) -> bool:
    """True when WinZapp may exit; asks first if something would be lost: a
    voice message being recorded, then messages waiting to be sent.

    Only for an exit the person asked for (the window's close with "exit", the
    Exit menu and tray item, closing the current account), never for the
    Windows session ending (no dialog may hold a logoff: the recording is lost
    there, as it always was) or a quit WinZapp decides itself. The default
    button, and Escape, keep WinZapp open. A recording is discarded only once
    every question has been answered "exit": cancelling the second dialog
    leaves it untouched and recording. A caller that can still back out after
    this (close_current_account asks once more) passes ``discard=False`` and
    calls ``discard_recordings(recording_panels(window))`` itself, at the
    point from which the exit cannot be cancelled.
    """
    recording = recording_panels(window)
    if recording:
        t = window.i18n.t
        if not _ask(window, t("exit_recording_message"), t("exit_recording_title"),
                    t("exit_recording_discard"), t("cancel")):
            return False
    count = unsent_message_count(getattr(window, "message_queue", None))
    if count > 0:
        t = window.i18n.t
        if not _ask(window, t("exit_unsent_message").format(count=count), t("exit_unsent_title"),
                    t("exit_unsent_exit"), t("exit_unsent_keep")):
            return False
    if discard:
        discard_recordings(recording)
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
