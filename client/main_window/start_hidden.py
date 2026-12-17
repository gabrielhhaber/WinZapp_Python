"""Start in the system tray: the "start_hidden" setting (issue 1157).

With it on, WinZapp starts and connects as usual but never shows its window:
only the tray icon (and the global shortcut) bring it up. It applies to every
start: Windows sign-in, a manual start and the restart after an update.
"""


def start_hidden_wanted(general: dict, paired: bool) -> bool:
    """True when this start should leave the window hidden.

    Not without the tray icon (nothing would bring the window back) and not
    for an account that still has to pair (the pairing needs the window).
    """
    if not general.get("start_hidden", False):
        return False
    if not general.get("show_tray_icon", True):
        return False
    return bool(paired)
