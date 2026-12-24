"""Keep the system notifications in step with what is unread.

One function, called wherever the app learns an unread count changed (a read
on the phone arriving as a chat update, a chat-list merge after a sync or a
reconnect, a delete): it hands the notification manager the chats' state and
the manager retires the notifications whose chat is read, refreshes the count of
those partly read, and removes the ones whose message is gone. The rule itself is
core.notification_ledger; the removal is the platform adapter's.

Event driven: nothing here runs on a timer, and with no notification on
screen it returns at once.
"""

import logging


def reconcile_notifications(window) -> int:
    """Retire the notifications of chats that are read (or gone)."""
    manager = getattr(window, "notification_manager", None)
    if manager is None:
        return 0
    chats = getattr(window, "chats", None) or {}
    try:
        return manager.retire_stale(chats)
    except Exception:
        logging.exception("[notify] retiring read notifications failed")
        return 0


def rename_chat_notification(window, old_jid: str, new_jid: str, merged: bool = False) -> None:
    """A chat moved from one key to another (@lid to phone number): call before
    the next reconcile, or its notification looks like a deleted chat's."""
    manager = getattr(window, "notification_manager", None)
    if manager is None:
        return
    try:
        manager.chat_renamed(old_jid, new_jid, merged)
    except Exception:
        logging.exception("[notify] moving a renamed chat's notification failed")


def sweep_system_notifications(window) -> bool:
    """Once a sync round has settled: remove what the system still holds for
    chats that are read now (toasts an earlier run left, or ones the ledger no
    longer knows). Selective: it does not wait for the other chats to be read.
    True when asked."""
    manager = getattr(window, "notification_manager", None)
    if manager is None:
        return False
    chats = getattr(window, "chats", None) or {}
    try:
        manager.sweep_system_notifications(chats)
    except Exception:
        logging.exception("[notify] sweeping the system notifications failed")
        return False
    return True


def retire_message_notifications(window, remote_jid, message_ids) -> int:
    """A message was revoked, deleted here or expired: if a notification shows
    it, the notification goes, whatever else in the chat is still unread. The
    withdrawn text must not stay readable in the notification area."""
    manager = getattr(window, "notification_manager", None)
    if manager is None or not message_ids or not remote_jid:
        return 0
    retired = 0
    try:
        for message_id in ({message_ids} if isinstance(message_ids, str) else message_ids):
            retired += bool(manager.retire_message(remote_jid, message_id))
    except Exception:
        logging.exception("[notify] retiring a withdrawn message's notification failed")
    return retired
