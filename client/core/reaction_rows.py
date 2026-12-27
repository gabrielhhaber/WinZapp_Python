"""Optional "reaction as its own row" (issue 1196).

A reaction normally decorates the row of the message it points at. With
Settings > Interface > Reactions > "Show received reactions as separate rows"
on, a reaction someone else added also gets a row of its own in the message
list, so a screen reader user walking the list finds out what arrived while
they were away. The reaction stays attached to the original message as well.
"""

SETTING_KEY = "reaction_rows_enabled"


def reaction_rows_enabled(settings) -> bool:
    """The setting's value (off by default)."""
    ui = (settings or {}).get("user_interface") or {}
    return bool(ui.get(SETTING_KEY, False))


def panel_reaction_rows_enabled(panel) -> bool:
    """The setting as seen from a conversation panel (False without a window)."""
    window = getattr(panel, "main_window", None)
    return reaction_rows_enabled(getattr(window, "settings", None))


def is_reaction_row(msg, enabled: bool) -> bool:
    """True when this reaction record is shown as a row of its own.

    Only a reaction from someone else with an emoji (an empty one is a
    removal), aimed at a chat message. A reaction to a status is always a row
    and is decided elsewhere (core.utils.reaction_targets_status).
    """
    if not enabled or not isinstance(msg, dict):
        return False
    if msg.get("messageType") != "reactionMessage":
        return False
    key = msg.get("key") or {}
    if key.get("fromMe"):
        return False
    reaction = (msg.get("message") or {}).get("reactionMessage") or {}
    if not (reaction.get("text") or "").strip():
        return False
    target = reaction.get("key") or {}
    if str(target.get("remoteJid") or "").endswith("@broadcast"):
        return False
    return bool(target.get("id"))


def reaction_row_text(i18n, emoji: str, preview: str) -> str:
    """The row's text; the sender is prefixed by the row renderer."""
    emoji = (emoji or "").strip()
    preview = " ".join((preview or "").split())
    if preview:
        return i18n.t("reaction_row_text").format(emoji=emoji, preview=preview)
    return i18n.t("reaction_row_text_no_preview").format(emoji=emoji)
