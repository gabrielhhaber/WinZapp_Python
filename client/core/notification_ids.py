"""Stable, private identifiers for system notifications.

A Windows toast carries a tag (one per chat) and a group (one per account), and
both are kept by the operating system, so after a full restart the app can still
find "the notification of this chat" and remove just that one. They are also
readable by anything that can list the toast history, so they must not hold a
phone number, a JID or message text: each is a keyed hash (HMAC-SHA-256) of the
chat key with a random secret that lives only in the account's data folder.
The same secret gives the same identifier after a restart; without it the
identifier tells nothing about the chat. The tag is not the key to anything
else and is never logged.
"""

import hashlib
import hmac
import logging
import os

#: Windows limits a toast tag and group to 64 characters.
_TAG_LENGTH = 32
_GROUP_LENGTH = 16

TAG_PREFIX = "wz"
GROUP_PREFIX = "wzg"
#: What the single-toast design of earlier versions used (no chat inside).
LEGACY_TAG = "winzapp_active"
LEGACY_GROUP = "winzapp_msgs"


def load_secret(path: str) -> bytes:
    """The account's notification secret: read when it exists, else made once.

    Never raises: if the file cannot be read or written, a secret that lasts
    for this run is used (the identifiers then do not survive a restart, which
    only costs the restart-time sweep, never a wrong removal).
    """
    try:
        with open(path, "rb") as handle:
            secret = handle.read()
        if len(secret) >= 16:
            return secret
    except OSError:
        pass
    secret = os.urandom(32)
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        temp = f"{path}.tmp"
        with open(temp, "wb") as handle:
            handle.write(secret)
        os.replace(temp, path)
    except OSError:
        logging.warning("[notify] the notification identifier secret could not be saved")
    return secret


def _digest(secret: bytes, purpose: bytes, value: str) -> str:
    return hmac.new(secret, purpose + b"\0" + value.encode("utf-8"), hashlib.sha256).hexdigest()


def chat_tag(secret: bytes, chat_key: str) -> str:
    return TAG_PREFIX + _digest(secret, b"tag", chat_key)[:_TAG_LENGTH]


def account_group(secret: bytes) -> str:
    return GROUP_PREFIX + _digest(secret, b"group", "")[:_GROUP_LENGTH]


def tag_index(secret: bytes, chat_keys) -> dict:
    """tag -> chat key for the given chats (to read a toast history back)."""
    return {chat_tag(secret, key): key for key in chat_keys}


def stale_tags(history_tags, secret: bytes, read_keys) -> list:
    """Of the tags found in the toast history, those that belong to a chat in
    *read_keys* (chats known to have no unread message). A tag that matches no
    such chat is left alone: it may belong to a chat with unread messages or
    one not loaded yet."""
    wanted = set(history_tags or ())
    if not wanted:
        return []
    return [tag for tag, key in tag_index(secret, read_keys).items() if tag in wanted]
