"""A batch delete never loses an unrelated message, never brings a deleted one
back, and never leaves rows hidden for good.

Real isolated database (DatabaseBridge on a temporary file), the real durable
journal and the real ordered writer. A "crash" is a writer and a journal object
that are simply abandoned and rebuilt over the same files, which is what a new
process sees.
"""
import asyncio
import threading
import time

import pytest
from cryptography.fernet import Fernet

from core.database_bridge import DatabaseBridge
from core.ordered_db_writes import OrderedDbWrites
from core.server_event_journal import Journal, op_delete_messages

JID = "5511900000001@s.whatsapp.net"
LID = "999999999999@lid"
OTHER = "5511900000002@s.whatsapp.net"


def _record(jid, i):
    return {"key": {"id": f"M{i}", "remoteJid": jid, "fromMe": False}, "messageTimestamp": 1000 + i,
            "messageType": "conversation", "message": {"conversation": "x"}}


@pytest.fixture
def env(tmp_path):
    key = Fernet.generate_key()
    db = DatabaseBridge(str(tmp_path / "t.db"), key)
    db.upsert_chat(JID, {"remoteJid": JID, "t": 1})
    db.upsert_chat(LID, {"remoteJid": LID, "t": 1})
    db.upsert_chat(OTHER, {"remoteJid": OTHER, "t": 1})

    class Env:
        pass

    e = Env()
    e.db, e.path, e.key = db, str(tmp_path / "journal.bin"), key
    e.journal = lambda: Journal(lambda: e.path, lambda: Fernet(key))
    e.ids = lambda jid: sorted(m["key"]["id"] for m in db.get_messages(jid, limit=500))
    e.locks = []

    def lock():
        release, held = threading.Event(), threading.Event()

        async def hold():
            async with db._db._write_lock:
                held.set()
                while not release.is_set():
                    await asyncio.sleep(0.01)

        asyncio.run_coroutine_threadsafe(hold(), db._loop)
        assert held.wait(10)
        e.locks.append(release)
        return release

    e.lock = lock
    yield e
    for release in e.locks:
        release.set()
    db.close()


def _fill(env, jid, rng):
    for i in rng:
        env.db.insert_message(jid, _record(jid, i))


def _wait(predicate, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class TestClosingRightAfterTheDelete:
    def test_a_quick_close_lets_the_delete_finish_and_empties_the_journal(self, env):
        _fill(env, JID, range(100))
        writer = OrderedDbWrites(get_db=lambda: env.db, journal=env.journal())
        writer.submit_op(op_delete_messages([JID], [f"M{i}" for i in range(0, 100, 2)]))
        assert writer.close(10)
        assert env.ids(JID) == sorted(f"M{i}" for i in range(1, 100, 2))
        assert env.journal().pending() == []

    def test_a_close_while_the_database_is_locked_leaves_the_change_in_the_journal(self, env):
        _fill(env, JID, range(20))
        release = env.lock()
        writer = OrderedDbWrites(get_db=lambda: env.db, journal=env.journal())
        writer.submit_op(op_delete_messages([JID], [f"M{i}" for i in range(20)]))
        started = time.monotonic()
        finished = writer.close(0.3)
        assert time.monotonic() - started < 2, "close is bounded"
        assert not finished and writer.unfinished() == 1
        pending = env.journal().pending()
        assert len(pending) == 1 and pending[0][1]["k"] == "delete_messages"
        release.set()
        assert _wait(lambda: env.ids(JID) == [])      # the call that was running ends when the lock goes


class TestARestartBeforeTheWriteEnded:
    def test_the_next_start_applies_the_change_the_old_process_never_did(self, env):
        _fill(env, JID, range(40))
        release = env.lock()
        old = OrderedDbWrites(get_db=lambda: env.db, journal=env.journal())
        old.submit_op(op_delete_messages([JID], [f"M{i}" for i in range(40)]))
        # The old process dies here: only the journal file survives.
        fresh_journal = env.journal()
        assert len(fresh_journal.pending()) == 1
        new = OrderedDbWrites(get_db=lambda: env.db, journal=fresh_journal)
        assert new.adopt_journal() == 1
        release.set()
        assert new.wait_for_pending(10) and _wait(lambda: env.ids(JID) == [])
        assert _wait(lambda: env.journal().pending() == [])

    def test_a_change_only_in_the_journal_is_replayed(self, env):
        _fill(env, JID, range(10))
        journal = env.journal()
        journal.append(op_delete_messages([JID], ["M1", "M2"]))
        restarted = OrderedDbWrites(get_db=lambda: env.db, journal=env.journal())
        assert restarted.adopt_journal() == 1 and restarted.wait_for_pending(10)
        assert env.ids(JID) == sorted(f"M{i}" for i in [0, *range(3, 10)])
        assert env.journal().pending() == []

    def test_a_failed_write_is_not_lost_and_is_recovered_at_the_next_start(self, env):
        _fill(env, JID, range(10))

        class Failing:
            def delete_messages(self, jid, ids):
                raise RuntimeError("disk")

        writer = OrderedDbWrites(get_db=lambda: Failing(), journal=env.journal())
        writer.submit_op(op_delete_messages([JID], ["M3", "M4"]))
        assert writer.wait_for_pending(5)
        rows = [_record(JID, 3), _record(JID, 5)]
        assert [r["key"]["id"] for r in OrderedDbWrites.hide_pending(writer.snapshot(), JID, rows)] == ["M5"]
        assert len(env.journal().pending()) == 1, "still recorded as not done"
        healthy = OrderedDbWrites(get_db=lambda: env.db, journal=env.journal())
        assert healthy.adopt_journal() == 1 and healthy.wait_for_pending(10)
        assert "M3" not in env.ids(JID) and "M4" not in env.ids(JID) and "M5" in env.ids(JID)
        assert healthy.snapshot() == ()


class TestOpeningTheConversationAgain:
    def test_rows_stay_hidden_while_the_write_waits_and_come_from_the_database_after(self, env):
        _fill(env, JID, range(30))
        release = env.lock()
        writer = OrderedDbWrites(get_db=lambda: env.db, journal=env.journal())
        gone = [f"M{i}" for i in range(0, 30, 3)]
        writer.submit_op(op_delete_messages([JID], gone))
        snapshot = writer.snapshot()
        read_before = [_record(JID, i) for i in range(30)]      # what a read taken now would hold
        shown = [m["key"]["id"] for m in OrderedDbWrites.hide_pending(snapshot, JID, read_before)]
        assert not set(shown) & set(gone) and len(shown) == 20
        release.set()
        assert writer.wait_for_pending(10)
        assert writer.snapshot() == ()
        assert not set(env.ids(JID)) & set(gone) and len(env.ids(JID)) == 20


class TestOtherJidFormsAndNeighbours:
    def test_only_the_chat_named_by_the_change_loses_messages(self, env):
        _fill(env, JID, range(5))
        _fill(env, OTHER, range(5))
        writer = OrderedDbWrites(get_db=lambda: env.db, journal=env.journal())
        writer.submit_op(op_delete_messages([JID], ["M0", "M1", "M2"]))
        assert writer.wait_for_pending(10)
        assert env.ids(JID) == ["M3", "M4"]
        assert env.ids(OTHER) == [f"M{i}" for i in range(5)], "the same ids in another chat are not ours"

    def test_a_delete_under_the_lid_follows_a_merge_into_the_phone_jid(self, env):
        """The writer is busy, the delete waits, and the chat's rows move from
        its @lid to its phone JID meanwhile."""
        env.db.insert_message(LID, _record(LID, 1))
        release = env.lock()
        writer = OrderedDbWrites(get_db=lambda: env.db, journal=env.journal())
        writer.submit_op(op_delete_messages([OTHER], ["M9"]))      # keeps the writer busy
        moved = threading.Event()
        real, env_db = env.db.delete_messages, env.db

        class Merging:
            def delete_messages(self, jid, ids):
                assert moved.wait(10)
                real(jid, ids)

        waiting = OrderedDbWrites(get_db=lambda: Merging(), journal=env.journal())
        waiting.submit_op(op_delete_messages({LID, JID}, ["M1"]))
        release.set()
        env_db.merge_or_rename_chat(LID, JID)
        assert env.ids(JID) == ["M1"], "the rows moved before the delete ran"
        moved.set()
        assert waiting.wait_for_pending(10) and writer.wait_for_pending(10)
        assert env.ids(JID) == []

    def test_a_message_that_arrives_during_the_wait_is_kept(self, env):
        _fill(env, JID, range(10))
        release = env.lock()
        writer = OrderedDbWrites(get_db=lambda: env.db, journal=env.journal())
        writer.submit_op(op_delete_messages([JID], [f"M{i}" for i in range(10)]))
        arriving = threading.Thread(target=lambda: env.db.insert_message(JID, _record(JID, 500)))
        arriving.start()
        time.sleep(0.1)
        release.set()
        arriving.join(10)
        assert writer.wait_for_pending(10)
        assert env.ids(JID) == ["M500"]


class TestTheLastMessageAfterwards:
    def test_the_preview_follows_the_survivors_and_the_row_is_saved_off_the_window_thread(self, env):
        from main_window.chat_list import ChatListMixin
        records = [_record(JID, i) for i in range(5)]
        chat = {"remoteJid": JID, "messages": {"messages": {"records": list(records)}},
                "lastMessage": records[-1], "t": 1004}

        class Stub:
            chats = {JID: chat}
            db = type("D", (), {"upsert_chat": staticmethod(lambda *a: pytest.fail("blocking upsert"))})()
            _counts_as_last_message = staticmethod(lambda m: True)

        chat["messages"]["messages"]["records"] = records[:3]
        ChatListMixin._recompute_chat_last_message(Stub(), JID, persist=False)
        assert chat["lastMessage"]["key"]["id"] == "M2" and chat["t"] == 1002
        chat["messages"]["messages"]["records"] = []
        ChatListMixin._recompute_chat_last_message(Stub(), JID, persist=False)
        assert chat["lastMessage"] is None and chat["t"] == 0
