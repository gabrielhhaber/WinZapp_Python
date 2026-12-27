"""The Mac notification logic (macos/winzapp_mac/notify_center.py) with a fake
Notification Center, on any system: the module imports no Mac library. What
this does not show is the real UserNotifications framework; that needs a Mac."""

import importlib.util
import pathlib
from types import SimpleNamespace

import pytest

_PATH = pathlib.Path(__file__).resolve().parents[1] / "macos" / "winzapp_mac" / "notify_center.py"
pytestmark = pytest.mark.skipif(not _PATH.is_file(), reason="no macOS layer in this checkout")


def _load():
    spec = importlib.util.spec_from_file_location("notify_center_under_test", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


nc = _load() if _PATH.is_file() else None

A, B, C = "1@s.whatsapp.net", "2@s.whatsapp.net", "3@s.whatsapp.net"


class Content:
    def __init__(self, thread="", body="", title="", info=None):
        self._thread, self._body, self._title = thread, body, title
        self._info = info or {}

    def threadIdentifier(self):
        return self._thread

    def body(self):
        return self._body

    def setBody_(self, value):
        self._body = value

    def setTitle_(self, value):
        self._title = value

    def userInfo(self):
        return self._info


class Center:
    def __init__(self, delivered=()):
        self.removed_delivered, self.removed_pending, self.added = [], [], []
        self._delivered = list(delivered)

    def removeDeliveredNotificationsWithIdentifiers_(self, ids):
        self.removed_delivered += list(ids)

    def removePendingNotificationRequestsWithIdentifiers_(self, ids):
        self.removed_pending += list(ids)

    def getDeliveredNotificationsWithCompletionHandler_(self, handler):
        handler(self._delivered)

    def addNotificationRequest_withCompletionHandler_(self, request, handler):
        self.added.append(request)      # must stay empty: nothing is ever re-posted


def note(identifier, account="", thread=""):
    content = Content(thread, "text", "", {nc.ACCOUNT_FIELD: account} if account else {})
    request = SimpleNamespace(identifier=lambda: identifier, content=lambda: content)
    return SimpleNamespace(request=lambda: request)


MINE, OTHER = "acct-mine", "acct-other"


def test_only_that_chats_notification_is_removed():
    center = Center()
    nc.remove_chat(center, "tagA")
    assert center.removed_delivered == ["tagA"] and center.removed_pending == ["tagA"]


def test_no_center_or_no_key_does_nothing():
    nc.remove_chat(None, "tagA")
    nc.remove_chat(Center(), "")
    nc.remove_all_chats(None, MINE)
    nc.sweep(None, {"tagA"}, MINE)


def test_a_failing_center_never_raises():
    class Broken:
        def removeDeliveredNotificationsWithIdentifiers_(self, ids):
            raise RuntimeError("denied")

        def getDeliveredNotificationsWithCompletionHandler_(self, handler):
            raise RuntimeError("denied")
    nc.remove_chat(Broken(), "tagA")
    nc.sweep(Broken(), {"tagA"}, MINE)
    nc.remove_all_chats(Broken(), MINE)


def test_logout_removes_only_this_accounts_notifications():
    center = Center([note("t1", MINE), note("t2", OTHER), note("update-available"), note("old-key", thread="x")])
    nc.remove_all_chats(center, MINE)
    assert center.removed_delivered == ["t1"]


def test_logout_without_an_account_removes_nothing():
    center = Center([note("t1", MINE)])
    nc.remove_all_chats(center, "")
    assert center.removed_delivered == []


def test_the_sweep_removes_read_chats_whatever_the_others_are():
    center = Center([note("tA", MINE), note("tB", MINE), note("tC", MINE)])
    nc.sweep(center, {"tA", "tC"}, MINE)                    # B still unread
    assert center.removed_delivered == ["tA", "tC"]


def test_the_sweep_never_touches_another_account_with_the_same_identifier():
    center = Center([note("tA", OTHER), note("tA", MINE)])
    nc.sweep(center, {"tA"}, MINE)
    assert center.removed_delivered == ["tA"] and len(center.removed_delivered) == 1


def test_the_sweep_leaves_unknown_identifiers_and_notices():
    center = Center([note("update-available"), note("tA", MINE)])
    nc.sweep(center, {"tA"}, MINE)
    assert center.removed_delivered == ["tA"]


def test_nothing_is_ever_posted_again_by_a_removal():
    center = Center([note("tA", MINE)])
    nc.sweep(center, {"tA"}, MINE)
    nc.remove_all_chats(center, MINE)
    assert center.added == []
