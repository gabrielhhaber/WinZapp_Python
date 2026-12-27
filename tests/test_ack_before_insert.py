"""An ack that reaches the database before the row it belongs to is not lost.

The in-memory record is inserted from a worker and serialised under the
database's write lock, after any ack applied to the same dict, and a queued
status write waits behind that insert on the same lock. Either order ends with
the ack stored. Pinned here because the ack write itself skips a missing row.
"""
import asyncio
import threading
import time

import pytest
from cryptography.fernet import Fernet

from core.database_bridge import DatabaseBridge

JID = "7@s.whatsapp.net"


def _record(mid):
    return {"key": {"id": mid, "remoteJid": JID, "fromMe": True}, "messageTimestamp": 1700000000,
            "messageType": "conversation", "message": {"conversation": "hi"}, "MessageUpdate": []}


@pytest.fixture
def db(tmp_path):
    bridge = DatabaseBridge(str(tmp_path / "t.db"), Fernet.generate_key())
    yield bridge
    bridge.close()


def _hold_write_lock(db):
    """Keep the database's write lock for a while, from its own loop."""
    held, release = threading.Event(), threading.Event()

    async def hold():
        async with db._db._write_lock:
            held.set()
            while not release.is_set():
                await asyncio.sleep(0.005)
    asyncio.run_coroutine_threadsafe(hold(), db._loop)
    assert held.wait(5)
    return release


def _stored_status(db, mid):
    return (db.get_message_by_id(JID, mid) or {}).get("MessageUpdate", [{}])[-1].get("status")


def test_the_ack_arrives_while_the_insert_waits_for_the_lock(db):
    release = _hold_write_lock(db)
    msg = _record("a")
    inserter = threading.Thread(target=lambda: db.insert_message(JID, msg))
    inserter.start()
    time.sleep(0.1)                                   # the insert is queued behind the lock
    msg["MessageUpdate"].append({"status": "3"})      # what on_message_status_update does
    db.queue_message_status(JID, msg)
    release.set()
    inserter.join(10)
    deadline = time.time() + 5
    while _stored_status(db, "a") != "3" and time.time() < deadline:
        time.sleep(0.05)
    assert _stored_status(db, "a") == "3"


def test_the_ack_is_queued_before_the_insert_even_starts(db):
    release = _hold_write_lock(db)
    msg = _record("b")
    msg["MessageUpdate"].append({"status": "4"})
    db.queue_message_status(JID, msg)                 # a write that finds no row yet
    inserter = threading.Thread(target=lambda: db.insert_message(JID, msg))
    inserter.start()
    time.sleep(0.1)
    release.set()
    inserter.join(10)
    assert _stored_status(db, "b") == "4"
