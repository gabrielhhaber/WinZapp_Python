"""Archive, delete, mute, block, pin and clear no longer wait for SQLite.

Measured with a synthetic database under a running backfill: every one of
these calls took about 140 ms on the window's thread (50 archives: 16 s). The
database stand-in here raises if the window's thread touches it directly.
"""
import time

from main import MainWindow
import main_window.chat_actions as chat_actions


class _Db:
    def __init__(self):
        self.metadata = []

    def queue_metadata(self, key, value):
        self.metadata.append((key, value))

    def __getattr__(self, name):
        raise AssertionError(f"the window's thread called db.{name}() directly")


class _Window:
    _set_archived_state = MainWindow._set_archived_state
    delete_chat_local = MainWindow.delete_chat_local

    def __init__(self):
        self.db = _Db()
        self._archived_chats, self._deleted_chats = set(), set()
        self.chats = {f"{i}@s.whatsapp.net": {"remoteJid": f"{i}@s.whatsapp.net"} for i in range(50)}
        self.saved, self.refreshed = [], 0
        self._lid_to_phone, self._phone_to_lid = {}, {}

    def _normalize_jid(self, jid):
        return jid

    def _schedule_save(self, dirty_jid=None, contacts_dirty=False):
        self.saved.append(dirty_jid)

    def _schedule_set_chats(self):
        self.refreshed += 1

    def _forget_chat_lock(self, jid):
        pass


def test_archiving_fifty_chats_is_instant_and_writes_the_latest_state():
    window = _Window()
    started = time.monotonic()
    for jid in list(window.chats):
        window._set_archived_state(jid, True)
    assert time.monotonic() - started < 0.5
    assert window.db.metadata[-1][0] == "archived_chats"
    assert set(window.db.metadata[-1][1]) == set(window.chats)
    assert set(window.saved) == set(window.chats)


def test_deleting_a_chat_queues_one_journaled_change(monkeypatch):
    window = _Window()
    sent = []
    monkeypatch.setattr(chat_actions, "submit_db_write", lambda mw, op: sent.append(op))
    jid = "7@s.whatsapp.net"
    window.chats[jid] = {}
    window.delete_chat_local(jid)
    assert len(sent) == 1
    assert sent[0]["k"] == "delete_chat" and sent[0]["jid"] == jid
    assert isinstance(sent[0]["before"], int)
    assert window.db.metadata[-1][0] == "deleted_chats"
    assert jid not in window.chats


def test_a_journaled_chat_delete_reaches_the_database():
    from core.server_event_journal import apply_op, op_delete_chat

    class Db:
        deleted = []

        def delete_chat_through(self, jid, before, ids=()):
            self.deleted.append((jid, before, list(ids)))

    apply_op(Db(), op_delete_chat("7@s.whatsapp.net", before=500, ids=["a"]))
    assert Db.deleted == [("7@s.whatsapp.net", 500, ["a"])]


def test_a_message_that_arrives_while_the_delete_waits_survives_it(tmp_path):
    """Real database: the delete is bounded by time, so a newer message stays
    and so does the row it belongs to; once nothing is left the row goes too."""
    from cryptography.fernet import Fernet
    from core.database_bridge import DatabaseBridge
    jid = "7@s.whatsapp.net"

    def record(mid, ts):
        return {"key": {"id": mid, "remoteJid": jid, "fromMe": False}, "messageTimestamp": ts,
                "messageType": "conversation", "message": {"conversation": "x"}}

    db = DatabaseBridge(str(tmp_path / "t.db"), Fernet.generate_key())
    try:
        db.upsert_chat(jid, {"remoteJid": jid, "t": 300})
        db.insert_message(jid, record("old", 100))
        db.insert_message(jid, record("new", 300))
        db.delete_chat_through(jid, 200)
        assert [m["key"]["id"] for m in db.get_messages(jid, limit=50)] == ["new"]
        assert jid in db.get_chats()
        db.delete_chat_through(jid, 400)
        assert db.get_messages(jid, limit=50) == []
        assert jid not in db.get_chats()
    finally:
        db.close()


def test_a_chat_delete_also_removes_what_the_window_held_whatever_its_clock(tmp_path):
    """Rows the window held are named, so a clock a few seconds ahead of the
    deleting machine does not leave them; a row it never held and that is
    newer stays, and so does the chat row then."""
    from cryptography.fernet import Fernet
    from core.database_bridge import DatabaseBridge
    jid = "7@s.whatsapp.net"

    def record(mid, ts):
        return {"key": {"id": mid, "remoteJid": jid, "fromMe": False}, "messageTimestamp": ts,
                "messageType": "conversation", "message": {"conversation": "x"}}

    db = DatabaseBridge(str(tmp_path / "t.db"), Fernet.generate_key())
    try:
        db.upsert_chat(jid, {"remoteJid": jid, "t": 300})
        db.insert_message(jid, record("held-ahead-of-clock", 500))
        db.insert_message(jid, record("arrived-later", 500))
        db.delete_chat_through(jid, 200, ["held-ahead-of-clock"])
        assert [m["key"]["id"] for m in db.get_messages(jid, limit=50)] == ["arrived-later"]
        assert jid in db.get_chats()
    finally:
        db.close()


def test_the_queued_chat_delete_carries_the_ids_the_window_held():
    window = _Window()
    sent = []
    import pytest as _pytest
    mp = _pytest.MonkeyPatch()
    mp.setattr(chat_actions, "submit_db_write", lambda mw, op: sent.append(op))
    try:
        jid = "7@s.whatsapp.net"
        window.chats[jid] = {"messages": {"messages": {"records": [
            {"key": {"id": "m1"}}, {"key": {"id": "m2"}}, "odd"]}}}
        window.delete_chat_local(jid)
    finally:
        mp.undo()
    assert sent[0]["ids"] == ["m1", "m2"]


def test_a_chat_delete_naming_thousands_of_ids_removes_them_all(tmp_path):
    from cryptography.fernet import Fernet
    from core.database_bridge import DatabaseBridge
    jid = "7@s.whatsapp.net"

    def record(mid, ts):
        return {"key": {"id": mid, "remoteJid": jid, "fromMe": False}, "messageTimestamp": ts,
                "messageType": "conversation", "message": {"conversation": "x"}}

    db = DatabaseBridge(str(tmp_path / "t.db"), Fernet.generate_key())
    try:
        db.upsert_chat(jid, {"remoteJid": jid, "t": 300})
        db.insert_messages_batch(jid, [record(f"m{i}", 500 + i) for i in range(2500)])
        db.insert_message(jid, record("arrived-later", 9000))
        db.delete_chat_through(jid, 100, [f"m{i}" for i in range(2500)])
        assert [m["key"]["id"] for m in db.get_messages(jid, limit=5000)] == ["arrived-later"]
        assert jid in db.get_chats()
    finally:
        db.close()


def test_a_queued_chat_delete_hides_the_old_messages_from_a_read_but_not_a_new_one():
    """Until the delete reaches the database a read must not bring the chat's
    old messages back; a message that arrived after the delete stays visible."""
    from core.server_event_journal import op_delete_chat, tombstone_for
    jid = "5511999990000@s.whatsapp.net"
    tomb = tombstone_for(op_delete_chat(jid, before=1000, ids=["held"]))
    old = {"key": {"id": "old"}, "messageTimestamp": 900}
    held = {"key": {"id": "held"}, "messageTimestamp": 5000}
    new = {"key": {"id": "new"}, "messageTimestamp": 1000}
    assert tomb.hides(jid, old) and tomb.hides(jid, held)
    assert not tomb.hides(jid, new)
    assert not tomb.hides("other@s.whatsapp.net", old)


def test_a_direct_writer_of_a_queued_key_is_not_overwritten_by_the_older_value(tmp_path):
    """Restoring a deleted chat while its "deleted" mark still waits behind
    queued messages must leave it restored after a restart."""
    from types import SimpleNamespace
    from cryptography.fernet import Fernet
    from core import deleted_chats
    from core.database_bridge import DatabaseBridge
    jid = "7@s.whatsapp.net"
    db = DatabaseBridge(str(tmp_path / "t.db"), Fernet.generate_key())
    try:
        for i in range(500):
            db.queue_message(jid, {"key": {"id": f"m{i}", "remoteJid": jid, "fromMe": False},
                                   "messageTimestamp": i + 1, "messageType": "conversation",
                                   "message": {"conversation": "x"}})
        db.queue_metadata("deleted_chats", [jid])
        assert deleted_chats.restore(SimpleNamespace(db=db, _deleted_chats={jid}), jid)
        assert db.wait_for_event_writes(timeout=30)
        assert db.get_metadata_json("deleted_chats", None) == []
    finally:
        db.close()


def test_normalizing_chats_queues_the_archive_set():
    window = _Window()
    window._sync_phone_chat_lock = lambda *a: False
    jid = "7@s.whatsapp.net"
    MainWindow.normalize_chats(window, {jid: {"remoteJid": jid, "archive": True}})
    assert window.db.metadata == [("archived_chats", [jid])]


def test_waiting_for_queued_writes_is_bounded_and_leaves_the_database_open(tmp_path):
    import asyncio
    from cryptography.fernet import Fernet
    from core.database_bridge import DatabaseBridge
    db = DatabaseBridge(str(tmp_path / "t.db"), Fernet.generate_key())
    try:
        real = db._db.set_metadata_json
        release = asyncio.Event()

        async def slow(key, value):
            await release.wait()
            await real(key, value)

        db._db.set_metadata_json = slow
        db.queue_metadata("deleted_chats", ["a"])
        assert db.wait_for_event_writes(timeout=0.1) is False
        db._loop.call_soon_threadsafe(release.set)
        assert db.wait_for_event_writes(timeout=10) is True
        assert db.get_metadata_json("deleted_chats", None) == ["a"]
    finally:
        db.close()


def test_a_resync_keeps_a_metadata_value_that_is_still_queued(tmp_path):
    import asyncio
    import threading
    from cryptography.fernet import Fernet
    from core.database_bridge import DatabaseBridge
    db = DatabaseBridge(str(tmp_path / "t.db"), Fernet.generate_key())
    try:
        real = db._db.set_metadata_json
        release = asyncio.Event()
        entered = threading.Event()

        async def slow(key, value):
            entered.set()
            await release.wait()
            await real(key, value)

        db._db.set_metadata_json = slow
        db.queue_metadata("archived_chats", ["first"])
        assert entered.wait(5)
        db.queue_metadata("deleted_chats", ["a"])
        opener = threading.Timer(0.05, db._loop.call_soon_threadsafe, (release.set,))
        opener.start()
        db.save_full_state({}, clear_metadata=False)
        opener.join()
        assert db.get_metadata_json("deleted_chats", None) == ["a"]
    finally:
        db.close()
