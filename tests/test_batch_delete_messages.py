"""Removing many messages at once costs the window thread nothing.

remove_messages_by_id() used to call db.delete_message() once per id on the
window's thread, each call waiting for the database loop: on an isolated
database 100 ids held the window for about 250 ms and 1000 ids for about
2600 ms, and a locked database held it for as long as the lock lasted. The
ids now go to the ordered, durable writer as one change (core/ordered_db_writes.py).
"""
import threading
import time

import pytest

from core.ordered_db_writes import OrderedDbWrites, submit_db_write
from core.server_event_journal import (
    DELETE_CHUNK, apply_op, is_valid_op, op_delete_messages, tombstone_for)

JID = "5511900000001@s.whatsapp.net"


def _record(i):
    return {"key": {"id": f"M{i}", "remoteJid": JID, "fromMe": False},
            "messageTimestamp": 1000 + i, "messageType": "conversation",
            "message": {"conversation": "x"}}


class _Db:
    def __init__(self):
        self.calls = []

    def delete_messages(self, jid, ids):
        self.calls.append((jid, list(ids)))


class TestTheChange:
    def test_a_long_list_is_applied_in_chunks(self):
        db = _Db()
        apply_op(db, op_delete_messages([JID], [f"M{i}" for i in range(DELETE_CHUNK * 2 + 200)]))
        assert [len(ids) for _, ids in db.calls] == [DELETE_CHUNK, DELETE_CHUNK, 200]
        assert {jid for jid, _ in db.calls} == {JID}

    def test_it_is_a_valid_change_and_hides_exactly_its_ids(self):
        op = op_delete_messages([JID], ["a", "b"])
        assert is_valid_op(op)
        tomb = tombstone_for(op)
        assert tomb.hides(JID, {"key": {"id": "a"}}) and tomb.hides(JID, {"key": {"id": "b"}})
        assert not tomb.hides(JID, {"key": {"id": "c"}})
        assert not tomb.hides("other@s.whatsapp.net", {"key": {"id": "a"}})

    def test_every_address_form_of_the_chat_is_deleted_from_and_hidden(self):
        db, lid = _Db(), "999999999999@lid"
        op = op_delete_messages({JID, lid}, ["a"])
        apply_op(db, op)
        assert sorted(jid for jid, _ in db.calls) == sorted([JID, lid])
        assert tombstone_for(op).hides(lid, {"key": {"id": "a"}})

    def test_no_id_means_no_call_and_a_missing_field_is_unusable(self):
        db = _Db()
        apply_op(db, op_delete_messages([JID], []))
        assert db.calls == []
        assert not is_valid_op({"k": "delete_messages", "aliases": [JID]})


class TestOnARealDatabase:
    @pytest.fixture
    def db(self, tmp_path):
        from cryptography.fernet import Fernet
        from core.database_bridge import DatabaseBridge
        bridge = DatabaseBridge(str(tmp_path / "t.db"), Fernet.generate_key())
        bridge.upsert_chat(JID, {"remoteJid": JID, "t": 1})
        yield bridge
        bridge.close()

    def _fill(self, db, count):
        for i in range(count):
            db.insert_message(JID, _record(i))

    def test_only_the_named_messages_of_that_chat_go(self, db):
        self._fill(db, 30)
        db.insert_message("other@s.whatsapp.net", _record(0))
        db.delete_messages(JID, [f"M{i}" for i in range(0, 30, 2)])
        left = {m["key"]["id"] for m in db.get_messages(JID, limit=100)}
        assert left == {f"M{i}" for i in range(1, 30, 2)}
        assert db.has_message("other@s.whatsapp.net", "M0")

    def test_more_ids_than_sqlite_has_variables_for(self, db):
        self._fill(db, 1200)
        apply_op(db, op_delete_messages([JID], [f"M{i}" for i in range(1200)]))
        assert db.get_messages(JID, limit=2000) == []

    def test_a_batch_that_fails_half_way_leaves_no_transaction_open(self, db):
        """An open one makes the next batch insert fail and lose its message."""
        self._fill(db, 5)

        async def trap():
            conn = await db._db._ensure_conn()
            await conn.execute(
                "CREATE TRIGGER t BEFORE DELETE ON messages WHEN old.message_id='M2' "
                "BEGIN SELECT RAISE(ABORT, 'no'); END")
            await conn.commit()

        db._call(trap())
        for failing in (lambda: db.delete_messages(JID, ["M0", "M1", "M2"]),
                        lambda: db.delete_message(JID, "M2")):
            with pytest.raises(Exception):
                failing()
            assert not db._call(_in_transaction(db))
        assert db.has_message(JID, "M0"), "all or nothing"
        db.insert_messages_batch(JID, [_record(9)])
        assert db.has_message(JID, "M9")

    def test_deleting_twice_or_an_unknown_id_is_harmless(self, db):
        self._fill(db, 3)
        apply_op(db, op_delete_messages([JID], ["M0", "nope"]))
        apply_op(db, op_delete_messages([JID], ["M0"]))
        assert {m["key"]["id"] for m in db.get_messages(JID, limit=10)} == {"M1", "M2"}

    def test_a_locked_database_does_not_hold_the_window_thread(self, db):
        import asyncio
        self._fill(db, 50)
        release, held = threading.Event(), threading.Event()

        async def hold():
            async with db._db._write_lock:
                held.set()
                while not release.is_set():
                    await asyncio.sleep(0.01)

        asyncio.run_coroutine_threadsafe(hold(), db._loop)
        assert held.wait(10)
        mw = type("W", (), {})()
        mw.db = db
        mw._server_event_writes = writer = OrderedDbWrites(get_db=lambda: db)
        started = time.monotonic()
        submit_db_write(mw, op_delete_messages([JID], [f"M{i}" for i in range(50)]))
        assert time.monotonic() - started < 1.0, "the window thread waited for the lock"
        # While it waits, a read that takes its snapshot first never shows the rows.
        shown = OrderedDbWrites.hide_pending(writer.snapshot(), JID, _read_unlocked(db))
        assert shown == []
        release.set()
        assert writer.wait_for_pending(10)
        assert db.get_messages(JID, limit=100) == []
        assert writer.unfinished() == 0


async def _in_transaction(db):
    return (await db._db._ensure_conn()).in_transaction


def _read_unlocked(db):
    return [_record(i) for i in range(50)]      # what a read taken before the delete would hold


class TestAFailureIsRetriedNotLost:
    def test_a_failing_database_keeps_the_rows_hidden_and_the_change_queued(self):
        class Failing:
            def delete_messages(self, jid, ids):
                raise RuntimeError("locked")

        writer = OrderedDbWrites(get_db=lambda: Failing())
        writer.submit_op(op_delete_messages([JID], ["a", "b"]))
        assert writer.wait_for_pending(5)
        assert writer.failures >= 1
        assert writer.unfinished() == 1, "kept for the next change and the next start"
        rows = [{"key": {"id": "a"}}, {"key": {"id": "z"}}]
        assert OrderedDbWrites.hide_pending(writer.snapshot(), JID, rows) == [{"key": {"id": "z"}}]

    def test_a_failure_does_not_become_one_call_per_id_on_the_window_thread(self):
        calls = []

        class Failing:
            def delete_messages(self, jid, ids):
                calls.append(threading.current_thread().name)
                raise RuntimeError("locked")

            def delete_message(self, jid, mid):
                calls.append("single on " + threading.current_thread().name)

        mw = type("W", (), {})()
        mw.db = Failing()
        mw._server_event_writes = writer = OrderedDbWrites(get_db=lambda: mw.db)
        submit_db_write(mw, op_delete_messages([JID], [f"M{i}" for i in range(300)]))
        writer.wait_for_pending(5)
        assert all(not c.startswith("single") for c in calls)
        assert all(c != threading.current_thread().name for c in calls)


class TestThePanelHandsTheIdsOverOnce:
    @pytest.fixture(autouse=True)
    def _account(self, tmp_path, monkeypatch):
        import app_paths
        previous = app_paths.active_account_id()
        monkeypatch.setattr(app_paths, "_data_root", lambda: str(tmp_path))
        app_paths.set_active_account("acct-under-test")
        yield
        app_paths.set_active_account(previous)

    def test_one_change_for_all_ids_and_no_call_on_the_window_thread(self):
        from tests.test_phone_side_sync import _RemovalStub, _msg
        records = [_msg(f"id{i}") for i in range(300)]
        panel = _RemovalStub(
            records, conversation={"remoteJid": "j@g.us", "messages": {"messages": {"records": list(records)}}})
        ops = []
        panel.main_window._server_event_writes = type("Q", (), {"submit_op": lambda self, op: ops.append(op)})()
        seen = []
        panel.main_window._recompute_chat_last_message = lambda jid, persist=True: seen.append(("last", persist))
        panel.main_window._schedule_save = lambda dirty_jid=None: seen.append(("save", dirty_jid))
        panel.remove_messages_by_id({f"id{i}" for i in range(0, 300, 2)}, focus_previous=True)
        assert ("last", False) in seen and ("save", "j@g.us") in seen, \
            "the chat row is saved by the debounced save, not by a blocking upsert"
        assert len(ops) == 1 and ops[0]["k"] == "delete_messages" and ops[0]["aliases"] == ["j@g.us"]
        assert set(ops[0]["ids"]) == {f"id{i}" for i in range(0, 300, 2)}
        assert panel.db.deleted == [], "nothing was deleted from the database on the window thread"
        remaining = panel.conversation["messages"]["messages"]["records"]
        assert len(remaining) == 150 and len(panel._sorted_messages) == 150
