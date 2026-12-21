"""Saving who may send in each group never holds the window.

A live group event saved the permissions on the UI thread, behind a sync's
contact write in the same database: the window froze for 3.2 s. The write now
goes to the ordered writer, and says what memory holds when it runs.
"""

import threading
import time
import types

from core.ordered_writer import OrderedWriter
from main_window.groups import GroupsMixin


class _Db:
    def __init__(self):
        self.release = threading.Event()
        self.saved = []

    def set_metadata_json(self, key, value):
        self.release.wait(5)
        self.saved.append((key, value, threading.current_thread().name))


def _window(writer=None):
    window = types.SimpleNamespace(db=_Db(), _group_send_perms={"1@g.us": {"announce": True}})
    if writer is not None:
        window._identity_writer = writer
    return window


def test_a_busy_database_does_not_hold_the_ui_thread_and_the_newest_state_is_saved():
    writer = OrderedWriter("identity-db-writes")
    window = _window(writer)
    started = time.monotonic()
    # pytest runs on the main thread, which is the UI thread in the app.
    GroupsMixin._persist_group_send_perms(window)
    window._group_send_perms["2@g.us"] = {"announce": False}
    GroupsMixin._persist_group_send_perms(window)
    assert time.monotonic() - started < 0.5
    assert window.db.saved == []
    window.db.release.set()
    assert writer.drain(5)
    key, value, thread = window.db.saved[-1]
    assert key == "group_send_perms" and set(value) == {"1@g.us", "2@g.us"}
    assert thread == "identity-db-writes"


def test_without_a_writer_it_is_saved_at_once():
    window = _window()
    window.db.release.set()
    GroupsMixin._persist_group_send_perms(window)
    assert window.db.saved[0][:2] == ("group_send_perms", {"1@g.us": {"announce": True}})


def test_a_failed_write_is_logged_not_raised(caplog):
    window = _window()
    window.db = types.SimpleNamespace(set_metadata_json=lambda key, value: 1 / 0)
    GroupsMixin._persist_group_send_perms(window)
    assert "failed to persist send permissions" in caplog.text
