"""The warning for a local API port that is taken (Settings > Advanced).

WinZapp used to start offline, or on another port than the one chosen, and say
nothing: a program already on the port left the Neonize bridge unable to bind,
and a taken WPPConnect fixed port was swapped for an automatic one only in the
log. The notice names the port and what to do about it, is spoken at once and
shown in a box, once per message per run of the program.
"""

import logging

import wx


def port_notice(window, key: str, **values) -> bool:
    """Tell the user about a port problem: log it, speak it, and show a box
    (queued, since the caller may be inside __init__ or a worker thread: a
    modal box opened from there crashed once with 0x8001010d). The same *key*
    with the same *values* is said only once per run. Returns whether it was
    said now."""
    shown = window.__dict__.setdefault("_port_notices_shown", set())
    marker = (key, tuple(sorted(values.items())))
    if marker in shown:
        return False
    shown.add(marker)
    i18n = getattr(window, "i18n", None)
    if i18n is None:
        # Too early (no translations yet): the log is all there is to say it with.
        logging.warning("[port] %s %s", key, values)
        return False
    message = i18n.t(key).format(**values)
    title = i18n.t("port_notice_title")
    logging.warning("[port] %s", message)

    def _show():
        speak = getattr(window, "output", None)
        if callable(speak):
            try:
                speak(message, interrupt=True)
            except Exception:
                logging.debug("[port] could not speak the notice", exc_info=True)
        wx.MessageBox(message, title, wx.OK | wx.ICON_WARNING)

    wx.CallAfter(_show)
    return True
