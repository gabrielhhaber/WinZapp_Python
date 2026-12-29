"""Which entries of the server's chat list are conversations WinZapp lists.

Statuses (status@broadcast) go to the Status tab. A broadcast list
(<id>@broadcast) is no conversation, as on the phone: its messages are shown in
each contact's conversation. Channels (@newsletter) are not
conversations, and the Neonize bridge lists them without a name, so they stay out
of the conversation list unless Settings > Interface > Chats asks for them
("Show channels in the chat list": a tab of their own is planned, and WhatsApp
itself is trying channels in the chat list).
"""

_BROADCAST = "@broadcast"      # status@broadcast and every broadcast list
_CHANNEL = "@newsletter"


def channels_listed(settings) -> bool:
    """Whether the user asked for the channels in the conversation list (off by default)."""
    ui = settings.get("user_interface") if isinstance(settings, dict) else None
    return isinstance(ui, dict) and ui.get("show_channels_in_chat_list") is True


def is_listed_chat(jid, show_channels: bool = False) -> bool:
    if not isinstance(jid, str) or not jid or jid.endswith(_BROADCAST):
        return False
    return show_channels or not jid.endswith(_CHANNEL)
