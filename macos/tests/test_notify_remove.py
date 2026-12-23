"""Removing a chat's notification from macOS Notification Center, with a fake
center (the real UserNotifications needs the built app and a Mac).

Run from the repo root:  python3 -m pytest macos/tests/test_notify_remove.py -q
"""

import os
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(ROOT, "macos"), os.path.join(ROOT, "client"), os.path.join(ROOT, ".pydeps")]

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS layer")


def test_notify_mac_delegates_to_the_shared_notification_logic(monkeypatch):
    """The glue only: the logic itself is tested with a fake center in
    tests/test_notify_center.py, which also runs off the Mac."""
    from winzapp_mac import notify_mac, notify_center
    seen = []
    monkeypatch.setattr(notify_mac, "_center", "center")
    monkeypatch.setattr(notify_center, "remove_chat", lambda center, key: seen.append((center, key)))
    mgr = SimpleNamespace(_toast_tags=lambda jid: ["key:" + jid])
    notify_mac._remove_for_chat(mgr, "a")
    assert seen == [("center", "key:a")]
