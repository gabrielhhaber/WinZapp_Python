"""When a message of an archived chat notifies (Settings > Notifications).

The one rule, asked by every alert: a new message, an edit, a reaction, and a
queued one being checked again before it shows. A muted chat is decided by the
mute rules, not here. The default never notifies an archived chat, which is
WhatsApp's own default.
"""

from core.conversation_view import archived_panel_is_shown

#: Stored in settings["general"][SETTING_KEY]; the order of the Settings choice.
UNMUTED = "unmuted"          # like any other chat: notifies unless muted
WHEN_IN_USE = "when_in_use"  # only while the user is busy with archived chats
NEVER = "never"
MODES = (NEVER, UNMUTED, WHEN_IN_USE)
SETTING_KEY = "archived_notifications"


def archived_notifications_mode(settings) -> str:
    """The configured mode; anything unknown reads as the default."""
    value = ((settings or {}).get("general") or {}).get(SETTING_KEY)
    return value if value in MODES else NEVER


def silences_archived(mode: str, *, is_current_chat: bool, archived_panel_shown: bool,
                      last_opened_archived: bool) -> bool:
    """Whether *mode* keeps an archived chat's message quiet.

    *is_current_chat* is the conversation open and in front of the user: what
    arrives in it is being read, not notified, so no mode silences it.
    """
    if mode == UNMUTED or is_current_chat:
        return False
    if mode == NEVER:
        return True
    return not (archived_panel_shown or last_opened_archived)


def _is_archived(main_window, jid: str) -> bool:
    """Archived and not locked: the vault has its own policy, which wins."""
    is_locked = getattr(main_window, "is_chat_locked", None)
    if is_locked is not None and is_locked(jid):
        return False
    is_archived = getattr(main_window, "is_chat_archived", None)
    return bool(is_archived is not None and is_archived(jid))


def archived_chat_silenced(main_window, remote_jid: str, *,
                           is_current_chat: bool = False) -> bool:
    """Whether *remote_jid* is an archived chat that must not alert now."""
    mode = archived_notifications_mode(getattr(main_window, "settings", None))
    if mode == UNMUTED or not _is_archived(main_window, remote_jid):
        return False
    panel_shown = last_archived = False
    if mode == WHEN_IN_USE:
        # IsShown() only reads a flag, so the late check of a queued reaction
        # may ask it from the notification thread.
        panel_shown = archived_panel_is_shown(main_window)
        # Kept after the conversation is closed, on purpose.
        conversations = getattr(main_window, "conversations_panel", None)
        last_opened = getattr(conversations, "_last_open_jid", "") or ""
        last_archived = bool(last_opened) and _is_archived(main_window, last_opened)
    return silences_archived(
        mode, is_current_chat=is_current_chat, archived_panel_shown=panel_shown,
        last_opened_archived=last_archived)
