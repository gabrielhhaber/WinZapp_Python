"""Where focus lands when the global shortcut brings the window back from the
tray (Settings > Interface).

``last_focused`` returns to the control that had focus when the window was
hidden; ``chat_list`` always lands on the list of chats, as it always did
before. Only the global shortcut reads this: the tray icon and a second launch
keep landing on the open chat (``window_lifecycle._focus_after_restore``).
"""

SETTING = "tray_restore_focus"
LAST_FOCUSED = "last_focused"
CHAT_LIST = "chat_list"
MODES = (LAST_FOCUSED, CHAT_LIST)
DEFAULT = LAST_FOCUSED


def normalize(value):
    """*value* when it is a known mode, else the default."""
    return value if value in MODES else DEFAULT


def wants_last_focused(settings, from_global_shortcut):
    """Whether this restore should return to the control focused before hiding."""
    if not from_global_shortcut:
        return False
    ui = (settings or {}).get("user_interface", {})
    return normalize(ui.get(SETTING)) == LAST_FOCUSED


def wants_chat_list(settings, from_global_shortcut):
    """Whether this restore should always land on the list of chats."""
    if not from_global_shortcut:
        return False
    ui = (settings or {}).get("user_interface", {})
    return normalize(ui.get(SETTING)) == CHAT_LIST
