"""A chat counts as saved only when its write finished (core/dirty_chats.py and
ChatsStoreMixin._do_save). Real SQLite database, no window."""
import threading

import pytest
from cryptography.fernet import Fernet

from core.database_bridge import DatabaseBridge
from core.dirty_chats import DirtyChats, RETRY_DELAYS
from main_window.chats_store import ChatsStoreMixin

KEY = Fernet.generate_key()


class Window:
    _do_save = ChatsStoreMixin._do_save
    _dirty_chats = ChatsStoreMixin._dirty_chats
    _schedule_save = ChatsStoreMixin._schedule_save
    _arm_save_timer = ChatsStoreMixin._arm_save_timer
    _database_is_busy = staticmethod(ChatsStoreMixin._database_is_busy)

    def __init__(self, db):
        self.db = db
        self.chats = {}
        self.contacts = {}
        self._deleted_chats = set()
        self._save_timer = None
        self._save_timer_lock = threading.Lock()


class FlakyDb:
    """Wraps a real bridge; fails the first `fail` writes of every chat."""

    def __init__(self, real, fail=0):
        self.real, self.fail, self.calls = real, fail, 0

    def upsert_chat(self, jid, chat):
        self.calls += 1
        if self.fail > 0:
            self.fail -= 1
            raise RuntimeError("database is locked")
        return self.real.upsert_chat(jid, chat)

    def upsert_contacts_batch(self, contacts):
        return self.real.upsert_contacts_batch(contacts)


@pytest.fixture
def real_db(tmp_path):
    bridge = DatabaseBridge(str(tmp_path / "messages.db"), KEY)
    yield bridge
    bridge.close()


def chat(jid, name="x", unread=0):
    return {"id": jid, "remoteJid": jid, "name": name, "unreadCount": unread, "t": 1}


@pytest.fixture
def no_timers(monkeypatch):
    armed = []
    monkeypatch.setattr(Window, "_arm_save_timer", lambda self, d, retry=False: armed.append(d))
    return armed


def stored(db, jid):
    return db.get_chats().get(jid)


def test_a_failed_write_keeps_the_chat_pending_and_a_later_round_saves_it(real_db, no_timers):
    w = Window(FlakyDb(real_db, fail=1))
    w.chats["a@s.whatsapp.net"] = chat("a@s.whatsapp.net", "Ana", 3)
    w._dirty_chats().mark("a@s.whatsapp.net")
    w._do_save()                                              # locked
    assert stored(real_db, "a@s.whatsapp.net") is None
    assert w._dirty_chats().pending()
    assert no_timers == [RETRY_DELAYS[0]]                     # a retry is armed, not forgotten
    w._do_save()                                              # the lock is gone
    assert stored(real_db, "a@s.whatsapp.net")["name"] == "Ana"
    assert not w._dirty_chats().pending()
    assert len(no_timers) == 1


def test_only_the_chat_that_failed_is_kept(real_db, no_timers):
    w = Window(FlakyDb(real_db))
    for j in ("a@s.whatsapp.net", "b@s.whatsapp.net"):
        w.chats[j] = chat(j)
        w._dirty_chats().mark(j)
    original = w.db.upsert_chat
    w.db.upsert_chat = lambda jid, c: (_ for _ in ()).throw(RuntimeError("x")) if jid.startswith("a") else original(jid, c)
    w._do_save()
    assert stored(real_db, "b@s.whatsapp.net") is not None
    assert w._dirty_chats().take()[0] == {"a@s.whatsapp.net"}


def test_a_change_made_during_the_write_is_not_cleared_by_it(real_db, no_timers):
    jid = "a@s.whatsapp.net"
    w = Window(FlakyDb(real_db))
    w.chats[jid] = chat(jid, "old")
    w._dirty_chats().mark(jid)
    real = w.db.upsert_chat

    def slow_write(j, c):
        real(j, c)
        w.chats[jid] = chat(jid, "newer")         # the user changes it mid-write
        w._dirty_chats().mark(jid)

    w.db.upsert_chat = slow_write
    w._do_save()
    assert w._dirty_chats().pending()             # the newer state is still owed
    w.db.upsert_chat = real
    w._do_save()
    assert stored(real_db, jid)["name"] == "newer"


def test_a_failed_older_write_never_overwrites_newer_content_on_retry(real_db, no_timers):
    jid = "a@s.whatsapp.net"
    w = Window(FlakyDb(real_db, fail=1))
    w.chats[jid] = chat(jid, "old")
    w._dirty_chats().mark(jid)
    w._do_save()                                   # fails with "old"
    w.chats[jid] = chat(jid, "newer")
    w._dirty_chats().mark(jid)
    w._do_save()
    assert stored(real_db, jid)["name"] == "newer"   # the chat is read when written


def test_a_chat_deleted_after_a_failed_write_is_not_brought_back(real_db, no_timers):
    jid = "a@s.whatsapp.net"
    w = Window(FlakyDb(real_db, fail=1))
    w.chats[jid] = chat(jid)
    w._dirty_chats().mark(jid)
    w._do_save()
    del w.chats[jid]                               # deleted meanwhile
    w._do_save()
    assert stored(real_db, jid) is None
    assert not w._dirty_chats().pending()           # and nothing is kept for it


def test_retries_are_bounded(real_db, no_timers):
    jid = "a@s.whatsapp.net"
    w = Window(FlakyDb(real_db, fail=10 ** 6))
    w.chats[jid] = chat(jid)
    w._dirty_chats().mark(jid)
    w._do_save()                                   # the ordinary save that failed arms the first retry
    for _ in range(20):
        w._do_save(retry=True)
    assert no_timers == list(RETRY_DELAYS)         # five retries, then no endless loop
    assert w._dirty_chats().pending()              # still owed: the exit flush writes it


def test_a_closed_bridge_does_not_arm_a_retry(no_timers):
    class Closed(Exception):
        pass

    Closed.__name__ = "DatabaseBridgeClosed"

    class Db:
        def upsert_chat(self, *a):
            raise Closed()

    w = Window(Db())
    w.chats["a@s.whatsapp.net"] = chat("a@s.whatsapp.net")
    w._dirty_chats().mark("a@s.whatsapp.net")
    w._do_save()
    assert no_timers == [] and w._dirty_chats().pending()


def test_contacts_stay_pending_when_their_write_fails(no_timers):
    class Db:
        def upsert_contacts_batch(self, c):
            raise RuntimeError("locked")

    w = Window(Db())
    w._dirty_chats().mark_contacts()
    w._do_save()
    assert w._dirty_chats().take() == (set(), True)


def test_marks_from_many_threads_are_never_lost():
    dirty = DirtyChats()
    stop = threading.Event()
    taken = set()

    def taker():
        while not stop.is_set():
            taken.update(dirty.take()[0])

    t = threading.Thread(target=taker)
    t.start()
    marked = {f"{i}@s.whatsapp.net" for i in range(5000)}
    for jid in marked:
        dirty.mark(jid)
    stop.set()
    t.join()
    taken.update(dirty.take()[0])
    assert taken == marked


def test_a_saved_chat_survives_a_restart(tmp_path):
    path = str(tmp_path / "messages.db")
    first = DatabaseBridge(path, KEY)
    w = Window(first)
    w.chats["a@s.whatsapp.net"] = chat("a@s.whatsapp.net", "Ana", 2)
    w._dirty_chats().mark("a@s.whatsapp.net")
    w._arm_save_timer = lambda d: None
    w._do_save()
    first.close()
    second = DatabaseBridge(path, KEY)
    try:
        assert second.get_chats()["a@s.whatsapp.net"]["name"] == "Ana"
    finally:
        second.close()


def test_a_real_locked_database_loses_nothing_once_it_is_released(tmp_path, no_timers):
    import sqlite3
    path = str(tmp_path / "messages.db")
    bridge = DatabaseBridge(path, KEY)
    jid = "a@s.whatsapp.net"
    w = Window(bridge)
    w.chats[jid] = chat(jid, "Ana")
    # Another connection holds the write lock; SQLite's busy timeout is 5 s, so the
    # bridge call is made to give up quickly through a short-timeout wrapper.
    holder = sqlite3.connect(path, timeout=0)
    holder.execute("BEGIN IMMEDIATE")

    class Impatient:
        def upsert_chat(self, j, c):
            return bridge._call(bridge._db.upsert_chat(j, c), timeout=0.5)

    w.db = Impatient()
    w._dirty_chats().mark(jid)
    w._do_save()
    assert w._dirty_chats().pending()
    holder.rollback()
    holder.close()
    w.db = bridge
    w._do_save()
    assert bridge.get_chats()[jid]["name"] == "Ana"
    bridge.close()


def test_clearing_local_data_forgets_what_was_waiting(no_timers):
    from main_window.chats_store import discard_pending_chat_saves
    w = Window(None)
    w._dirty_chats().mark("a@s.whatsapp.net")
    w._dirty_chats().mark_contacts()

    class T:
        cancelled = False

        def cancel(self):
            self.cancelled = True

    timer = w._save_timer = T()
    discard_pending_chat_saves(w)
    assert timer.cancelled and w._save_timer is None and not w._dirty_chats().pending()
    discard_pending_chat_saves(object())          # a window with none of it: no error


def test_a_locked_database_costs_one_wait_per_round_not_one_per_chat(no_timers):
    calls = []

    class Locked:
        def upsert_chat(self, jid, chat_):
            calls.append(jid)
            raise RuntimeError("database is locked")

        def upsert_contacts_batch(self, contacts):
            calls.append("contacts")

    w = Window(Locked())
    jids = [f"{i}@s.whatsapp.net" for i in range(4)]
    for jid in jids:
        w.chats[jid] = chat(jid)
        w._dirty_chats().mark(jid)
    w._dirty_chats().mark_contacts()
    w._do_save()
    assert len(calls) == 1                                  # one attempt, not four
    assert w._dirty_chats().take() == (set(jids), True)    # all four and the contacts still owed


def test_ordinary_failed_rounds_do_not_use_up_the_retries(real_db, no_timers):
    jid = "a@s.whatsapp.net"
    w = Window(FlakyDb(real_db, fail=10 ** 6))
    w.chats[jid] = chat(jid)
    for _ in range(12):                                     # new messages, not retries
        w._dirty_chats().mark(jid)
        w._do_save()
    assert no_timers == [RETRY_DELAYS[0]] * 12              # the first step stays available
    w._do_save(retry=True)
    assert no_timers[-1] == RETRY_DELAYS[1] and w._dirty_chats().pending()   # the first retry is spent
    w._do_save(retry=True)
    assert no_timers[-1] == RETRY_DELAYS[2]                 # only retries advance it


# ── what a process that ends before the last save leaves behind ───────────────

def _message(mid, ts, text="hi"):
    return {"key": {"remoteJid": "a@s.whatsapp.net", "id": mid, "fromMe": False},
            "messageTimestamp": ts, "message": {"conversation": text}}


def test_a_process_that_ends_before_the_flush_loses_only_unread_and_archive_of_the_last_change(tmp_path):
    """Real database, a restart in between. The message rows are written on
    arrival, so they all survive; the chat row is the saved preview. What exists
    only in the unconfirmed write is the unread count and the archive flag (both
    owned by the server and reconciled by the next sync); the name, the last
    message and its time are in the earlier row or in the messages table."""
    path = str(tmp_path / "messages.db")
    jid = "a@s.whatsapp.net"
    first = DatabaseBridge(path, KEY)
    w = Window(first)
    w._arm_save_timer = lambda d, retry=False: None
    w.chats[jid] = chat(jid, "Ana", 3)
    w._dirty_chats().mark(jid)
    w._do_save()                                          # confirmed: unread 3
    first.insert_message(jid, _message("m1", 100))
    first.insert_message(jid, _message("m2", 200))        # arrives, written at once
    w.chats[jid] = chat(jid, "Ana", 0) | {"archived": True}   # read and archived ...
    w._dirty_chats().mark(jid)                            # ... saved only after 0.15 s
    first.close()                                         # the process ends first
    second = DatabaseBridge(path, KEY)
    try:
        row = second.get_chats()[jid]
        assert row["name"] == "Ana"                        # confirmed earlier
        assert row["unreadCount"] == 3 and not row.get("archived")   # the unconfirmed part
        ids = {m["key"]["id"] for m in second.get_messages(jid, limit=10)}
        assert ids == {"m1", "m2"}                         # every message survived
    finally:
        second.close()


def test_after_the_automatic_retries_run_out_the_exit_flush_still_writes_the_chat(real_db, no_timers):
    jid = "a@s.whatsapp.net"
    flaky = FlakyDb(real_db, fail=10 ** 6)
    w = Window(flaky)
    w.chats[jid] = chat(jid, "Ana", 5)
    w._dirty_chats().mark(jid)
    for _ in range(len(RETRY_DELAYS) + 1):
        w._do_save(retry=True)
    assert stored(real_db, jid) is None and w._dirty_chats().pending()   # not forgotten
    flaky.fail = 0                                                        # the database is back
    w._do_save()                                                          # exit flush or next traffic
    assert stored(real_db, jid)["unreadCount"] == 5 and not w._dirty_chats().pending()


def test_the_retry_that_meets_the_exit_flush_writes_once_and_does_not_double_up(real_db, no_timers):
    jid = "a@s.whatsapp.net"
    w = Window(FlakyDb(real_db))
    w.chats[jid] = chat(jid, "Ana", 1)
    w._dirty_chats().mark(jid)
    w._do_save(retry=True)
    w._do_save()                                          # the exit flush arrives right after
    assert w.db.calls == 1


def test_a_database_locked_through_every_automatic_retry_is_recovered_later_without_going_back(tmp_path, no_timers):
    """Real SQLite, a second connection holding the write lock through the first
    save and every one of the five automatic retries; the user changes the chat
    twice meanwhile. After the lock is gone the next ordinary save writes the
    NEWEST state, and the retries never touched the disk with an older one."""
    import sqlite3
    path = str(tmp_path / "messages.db")
    bridge = DatabaseBridge(path, KEY)
    jid, other = "a@s.whatsapp.net", "b@s.whatsapp.net"
    w = Window(bridge)
    w.chats[jid] = chat(jid, "v1", 1)
    w.chats[other] = chat(other, "other", 9)
    w._dirty_chats().mark(jid)
    w._dirty_chats().mark(other)
    holder = sqlite3.connect(path, timeout=0)
    holder.execute("BEGIN IMMEDIATE")
    writes = []

    class Impatient:
        def upsert_chat(self, j, c):
            writes.append((j, c.get("name")))
            return bridge._call(bridge._db.upsert_chat(j, c), timeout=0.3)

        def upsert_contacts_batch(self, contacts):
            return bridge.upsert_contacts_batch(contacts)

    w.db = Impatient()
    try:
        w._do_save()                                       # the first save: locked
        for round_number in range(len(RETRY_DELAYS) + 2):  # every automatic retry, and then some
            if round_number == 2:
                w.chats[jid] = chat(jid, "v2", 2)          # the user changes it meanwhile
                w._dirty_chats().mark(jid)
            if round_number == 4:
                w.chats[jid] = chat(jid, "v3", 3)
                w._dirty_chats().mark(jid)
            w._do_save(retry=True)
        assert no_timers == list(RETRY_DELAYS)             # bounded, then quiet
        assert w._dirty_chats().pending()                  # nothing forgotten
        assert bridge.get_chats() == {}                    # and nothing half written
    finally:
        holder.rollback()
        holder.close()
    w.db = bridge
    w._do_save()                                           # the lock is gone: next ordinary save
    saved = bridge.get_chats()
    assert saved[jid]["name"] == "v3" and saved[jid]["unreadCount"] == 3
    assert saved[other]["unreadCount"] == 9
    assert not w._dirty_chats().pending()
    # a late retry that still fires afterwards writes nothing older
    w._do_save(retry=True)
    assert bridge.get_chats()[jid]["name"] == "v3"
    bridge.close()
