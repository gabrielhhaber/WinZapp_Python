"""A row written late does not bring back a message deleted meanwhile
(core/message_insert.py)."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest

from core import ordered_db_writes
from core.message_insert import store_message_in_background
from core.ordered_db_writes import OrderedDbWrites, submit_db_write
from core.server_event_journal import op_clear, op_delete_chat, op_delete_message

JID, OTHER = "1@g.us", "2@g.us"


def _msg(mid="M", ts=100, **extra):
    return {"key": {"id": mid}, "messageTimestamp": ts, **extra}


class _Db:
    """Rows as the database keeps them: a delete of a missing one does nothing."""

    def __init__(self):
        self.rows = {}

    def insert_message(self, jid, message):
        self.rows[(jid, message["key"]["id"])] = message["messageTimestamp"]

    def delete_message(self, jid, mid):
        self.rows.pop((jid, mid), None)

    def delete_messages(self, jid, ids):
        for mid in ids:
            self.delete_message(jid, mid)

    def delete_chat_messages_through(self, jid, before, ids, keep):
        for key, ts in list(self.rows.items()):
            if key[0] == jid and ts < before and key[1] not in keep:
                del self.rows[key]

    def delete_chat_through(self, jid, before, ids):
        self.delete_chat_messages_through(jid, before, ids, ())


@pytest.fixture
def window():
    db = _Db()
    writer = OrderedDbWrites(get_db=lambda: db)
    with ThreadPoolExecutor(1) as pool:
        busy = Event()
        yield SimpleNamespace(db=db, _server_event_writes=writer, _msg_bg_executor=pool,
                              busy=busy, block=lambda: pool.submit(busy.wait, 5))
        busy.set()
    writer.close(5)


def _finish(window, future):
    window.busy.set()
    future.result(5)
    assert window._server_event_writes.wait_for_pending(5)


@pytest.mark.parametrize("change", [
    op_delete_message([JID], "M"), op_clear(JID, 200, [], []), op_delete_chat(JID, 200)])
def test_a_delete_that_ran_before_the_row_was_written_still_removes_it(window, change):
    window.block()                                      # the pool is downloading media
    future = store_message_in_background(window, JID, _msg(), "test")
    submit_db_write(window, change)
    assert window._server_event_writes.wait_for_pending(5)     # it found nothing
    _finish(window, future)
    assert window.db.rows == {}


@pytest.mark.parametrize("change", [
    op_delete_message([JID], "X"), op_delete_message([OTHER], "M"),
    op_clear(JID, 200, [], ["M"]), op_clear(JID, 50, [], [])])
def test_a_delete_of_something_else_leaves_it(window, change):
    window.block()
    future = store_message_in_background(window, JID, _msg(), "test")
    submit_db_write(window, change)
    _finish(window, future)
    assert window.db.rows == {(JID, "M"): 100}


def test_an_older_delete_does_not_touch_a_message_that_came_after_it(window):
    """History can bring an old message back on purpose."""
    submit_db_write(window, op_clear(JID, 200, [], []))
    _finish(window, store_message_in_background(window, JID, _msg(), "test"))
    assert window.db.rows == {(JID, "M"): 100}


def test_what_is_remembered_is_bounded(monkeypatch):
    monkeypatch.setattr(ordered_db_writes, "REMEMBERED", 4)
    writer = OrderedDbWrites(get_db=_Db)
    for number in range(10):
        writer.submit_op(op_delete_message([JID], str(number)))
    assert writer.wait_for_pending(5) and len(writer._latest) == 4
    assert writer.removed_since(0, JID, _msg("9")) and not writer.removed_since(10, JID, _msg("9"))
    writer.close(5)


def test_a_failed_write_is_logged_without_reaching_the_caller(window, caplog):
    window.db.insert_message = lambda *a: 1 / 0
    _finish(window, store_message_in_background(window, JID, _msg(), "edit"))
    assert "[edit] Failed to store message" in caplog.text


def test_the_stars_of_the_stored_copy_are_kept_only_when_asked(window):
    kept = []
    window._insert_message_preserving_stars = lambda jid, message: kept.append(jid)
    starred = _msg(_star_remote=True)
    _finish(window, store_message_in_background(window, JID, starred, "test", preserve_stars=True))
    assert kept == [JID] and window.db.rows == {}
    store_message_in_background(window, JID, starred, "test").result(5)
    store_message_in_background(window, JID, _msg("N"), "test", preserve_stars=True).result(5)
    assert kept == [JID] and len(window.db.rows) == 2
