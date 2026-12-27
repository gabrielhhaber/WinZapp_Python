"""Followed channels as rows of the chat list.

`list-chats` only knows the channels the engine happens to hold as chats: the
Neonize bridge stores nothing of a channel, so a channel followed long ago never
came back and only a recently followed one showed up. With "Show channels in the
chat list" on, the channels the account follows (the same read the Channels
window does) are added as list-chats rows for every one the listing lacks.
"""
import logging

from core import channels as ch


def missing_channel_rows(followed, listed_jids):
    """list-chats shaped rows for the followed channels *listed_jids* lacks.

    `t` is the creation time (or 1): a chat with no activity is dropped by the
    phantom-chat filter, and a channel with a known creation time is not one."""
    present = set(listed_jids)
    rows = []
    for channel in followed:
        if not channel.following or channel.jid in present:
            continue
        present.add(channel.jid)
        rows.append({
            "id": {"_serialized": channel.jid},
            "name": channel.name,
            "isGroup": False,
            "unreadCount": 0,
            "t": channel.created or 1,
            "muteExpiration": -1 if channel.muted else 0,
        })
    return rows


def add_followed_channels(connection, response_data):
    """Appends the missing followed channels to the list-chats rows, in place.
    A refused or failed read leaves the listing as it was."""
    listed = set()
    for chat in response_data:
        wpp_id = chat.get("id") if isinstance(chat, dict) else None
        jid = wpp_id.get("_serialized") if isinstance(wpp_id, dict) else wpp_id
        if isinstance(jid, str):
            listed.add(jid)
    try:
        followed = ch.list_channels(connection)
    except Exception as error:      # the channels read is optional here
        logging.info("[channel-chats] followed channels unavailable (%s)", type(error).__name__)
        return 0
    rows = missing_channel_rows(followed, listed)
    response_data.extend(rows)
    return len(rows)
