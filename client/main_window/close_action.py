"""What closing the window (X, Alt+F4) does: the "close_action" setting.

"background" hides WinZapp to the tray and keeps it running, "exit" quits and
"ask" asks each time. The setting replaced the older on/off "background_on_close"
(issue 1070): until a person picks one here, the old value decides.
"""
import wx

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
