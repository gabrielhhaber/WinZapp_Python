"""What WinZapp does to Notification Center, without importing any Mac library.

Everything here takes the notification center (and, where a request must be
built, the UserNotifications module) as an argument, so the logic can be run
with a fake on any system; notify_mac.py passes the real ones. The identifier
of a chat's notification is the account-scoped tag of core/notification_ids.py
(see notify_mac._dispatch) and its userInfo carries the account's group, so
removing "the notification of this chat" needs no record of an earlier run,
and one account never touches another account's notifications.
"""

import logging


def remove_chat(center, key):
    """The chat's notification: delivered (in Notification Center) and pending.
    Only that identifier; another chat's is never touched."""
    if center is None or not key:
        return
    try:
        center.removeDeliveredNotificationsWithIdentifiers_([key])
        center.removePendingNotificationRequestsWithIdentifiers_([key])
    except Exception:
        logging.debug("[notify_mac] could not remove a chat notification", exc_info=True)


ACCOUNT_FIELD = "wz_acct"


def _account_of(note) -> str:
    try:
        info = note.request().content().userInfo()
        return str((info or {}).get(ACCOUNT_FIELD, "") or "")
    except Exception:
        return ""


def remove_all_chats(center, account=""):
    """Every chat notification of this account (they carry its group in their
    userInfo). Another account's, and anything that is not a chat notification,
    such as an update notice, stays."""
    if center is None or not account:
        return

    def handle(delivered):
        ids = [str(n.request().identifier()) for n in delivered or () if _account_of(n) == account]
        if ids:
            center.removeDeliveredNotificationsWithIdentifiers_(ids)

    try:
        center.getDeliveredNotificationsWithCompletionHandler_(handle)
    except Exception:
        logging.debug("[notify_mac] could not list the notifications", exc_info=True)


def sweep(center, read_identifiers, account=""):
    """Of the notifications Notification Center holds (an earlier run's too),
    remove those of this account whose chat is read (*read_identifiers* are the
    identifiers of the read chats). Whether the other chats are read does not
    matter: the identifier is the chat."""
    if center is None or not account:
        return
    read = set(read_identifiers or ())

    def handle(delivered):
        stale = [str(n.request().identifier()) for n in delivered or ()
                 if str(n.request().identifier()) in read and _account_of(n) == account]
        if stale:
            center.removeDeliveredNotificationsWithIdentifiers_(stale)

    try:
        center.getDeliveredNotificationsWithCompletionHandler_(handle)
    except Exception:
        logging.debug("[notify_mac] could not list the notifications", exc_info=True)
