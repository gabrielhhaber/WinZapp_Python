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


def confirm_exit_with_unsent(window) -> bool:
    """True when WinZapp may exit; asks first if messages would be lost.

    Only for an exit the person asked for (the window's close with "exit", the
    Exit menu and tray item, closing the current account), never for the
    Windows session ending or a quit WinZapp decides itself. The default
    button, and Escape, keep WinZapp open.
    """
    count = unsent_message_count(getattr(window, "message_queue", None))
    if count <= 0:
        return True
    t = window.i18n.t
    message = t("exit_unsent_message").format(count=count)
    # Exit from the tray: the window still reports IsShown() (hidden with
    # SW_HIDE), and a plain dialog it owns opens unseen and unannounced.
    if parent_is_hidden(window):
        return choice_box(
            window, message, t("exit_unsent_title"),
            t("exit_unsent_exit"), t("exit_unsent_keep"),
            announce=lambda: window.output(message, interrupt=True))
    dialog = wx.MessageDialog(
        window, message, t("exit_unsent_title"),
        wx.OK | wx.CANCEL | wx.CANCEL_DEFAULT | wx.ICON_WARNING)
    dialog.SetOKCancelLabels(t("exit_unsent_exit"), t("exit_unsent_keep"))
    try:
        answer = dialog.ShowModal()
    finally:
        dialog.Destroy()
    return answer == wx.ID_OK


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
