"""A chat counts as saved only when its write finished (core/dirty_chats.py and
ChatsStoreMixin._do_save). Real SQLite database, no window."""
import sqlite3
import threading
import time

import pytest
from cryptography.fernet import Fernet

from core.database_bridge import DatabaseBridge, DatabaseBridgeClosed
from core.dirty_chats import DirtyChats, RETRY_DELAYS
from main_window import chats_store
from main_window.chats_store import ChatsStoreMixin
from main_window.identity import IdentityMixin
from main_window.window_lifecycle import WindowLifecycleMixin

KEY = Fernet.generate_key()


class Window:
    _do_save = ChatsStoreMixin._do_save
    _dirty_chats = ChatsStoreMixin._dirty_chats
    _schedule_save = ChatsStoreMixin._schedule_save
    _arm_save_timer = ChatsStoreMixin._arm_save_timer
    _save_round = ChatsStoreMixin._save_round
    _database_failed = staticmethod(ChatsStoreMixin._database_failed)
    _flush_pending_debounced_saves = WindowLifecycleMixin._flush_pending_debounced_saves
    _flush_pending_settings_save = lambda self: None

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
            raise sqlite3.OperationalError("database is locked")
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
    w.db.upsert_chat = lambda jid, c: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error")) if jid.startswith("a") else original(jid, c)
    w._do_save()
    owed = w._dirty_chats().take()[0]              # "b" too when "a" happened to come first
    assert "a@s.whatsapp.net" in owed
    assert (stored(real_db, "b@s.whatsapp.net") is None) == ("b@s.whatsapp.net" in owed)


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
    class Db:
        def upsert_chat(self, *a):
            raise DatabaseBridgeClosed("closing")

    w = Window(Db())
    w.chats["a@s.whatsapp.net"] = chat("a@s.whatsapp.net")
    w._dirty_chats().mark("a@s.whatsapp.net")
    w._do_save()
    assert no_timers == [] and w._dirty_chats().pending()


def test_contacts_stay_pending_when_their_write_fails(no_timers):
    class Db:
        def upsert_contacts_batch(self, c):
            raise sqlite3.OperationalError("database is locked")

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
            raise sqlite3.OperationalError("database is locked")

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


# ── the real timer: bursts, retries, rounds that overlap ─────────────────────

class RecordingDb:
    """Counts writes; `gate` holds them, `error` fails them."""

    def __init__(self):
        self.written, self.gate, self.entered, self.error = [], None, threading.Event(), None
        self.running = self.most_at_once = 0

    def upsert_chat(self, jid, data):
        self.running += 1
        self.most_at_once = max(self.most_at_once, self.running)
        self.entered.set()
        try:
            if self.gate is not None:
                assert self.gate.wait(10)
            if self.error is not None:
                raise self.error
            self.written.append((jid, data.get("name")))
        finally:
            self.running -= 1

    def upsert_contacts_batch(self, contacts):
        pass


class FakeTimer:
    """threading.Timer without the clock: a test fires it."""

    made = []

    def __init__(self, delay, target, kwargs=None):
        self.delay, self.target, self.kwargs, self.cancelled = delay, target, kwargs or {}, False
        FakeTimer.made.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


@pytest.fixture
def fake_timers(monkeypatch):
    import types
    FakeTimer.made = []
    # Only the module under test sees it: threading itself is left alone.
    fake = types.SimpleNamespace(**{n: getattr(threading, n) for n in dir(threading)
                                    if not n.startswith("__")})
    fake.Timer = FakeTimer
    monkeypatch.setattr(chats_store, "threading", fake)
    return FakeTimer.made


def live(timers):
    return [t for t in timers if not t.cancelled]


def test_a_burst_of_changes_is_one_round_after_the_last_one(fake_timers):
    w = Window(RecordingDb())
    for i in range(60):
        w.chats[f"{i}@s.whatsapp.net"] = chat(f"{i}@s.whatsapp.net")
        w._schedule_save()
    assert len(live(fake_timers)) == 1 and live(fake_timers)[0] is fake_timers[-1]
    assert w.db.written == []
    live(fake_timers)[0].target()
    assert len(w.db.written) == 60


def test_a_retry_gives_way_to_a_sooner_save_and_a_new_change_replaces_a_retry(fake_timers):
    w = Window(RecordingDb())
    w._arm_save_timer(0.15)
    w._arm_save_timer(2.0, retry=True)
    assert [t.delay for t in live(fake_timers)] == [0.15]
    w = Window(RecordingDb())
    fake_timers.clear()
    w._arm_save_timer(2.0, retry=True)
    w._arm_save_timer(0.15)
    assert [t.delay for t in live(fake_timers)] == [0.15]
    assert w._save_timer.kwargs == {"retry": False}


def test_a_retry_is_armed_when_the_last_timer_has_already_fired(fake_timers):
    w = Window(RecordingDb())
    w._arm_save_timer(0.0)
    time.sleep(0.02)                                    # its deadline is behind us
    w._arm_save_timer(2.0, retry=True)
    assert w._save_timer.delay == 2.0


def test_a_save_that_finds_a_round_running_is_done_after_it_never_beside_it(fake_timers):
    a, b = "a@s.whatsapp.net", "b@s.whatsapp.net"
    w = Window(RecordingDb())
    w.db.gate = threading.Event()
    w.chats[a] = chat(a)
    w._schedule_save(dirty_jid=a)
    running = threading.Thread(target=fake_timers[-1].target)
    running.start()
    assert w.db.entered.wait(10)
    w.chats[b] = chat(b)
    w._schedule_save(dirty_jid=b)
    armed = len(fake_timers)
    fake_timers[-1].target()                            # returns at once: a round is running
    w.db.gate.set()
    running.join(10)
    assert len(fake_timers) == armed + 1                # the running round asked for another
    fake_timers[-1].target()
    assert [jid for jid, _ in w.db.written] == [a, b] and w.db.most_at_once == 1


# ── the exit flush ───────────────────────────────────────────────────────────

def test_the_exit_flush_waits_for_a_failing_round_and_writes_what_it_could_not(fake_timers):
    jids = [f"{i}@s.whatsapp.net" for i in range(3)]
    w = Window(RecordingDb())
    w._shutting_down = True
    w.db.gate, w.db.error = threading.Event(), sqlite3.OperationalError("database is locked")
    for jid in jids:
        w.chats[jid] = chat(jid)
        w._dirty_chats().mark(jid)
    running = threading.Thread(target=w._do_save, kwargs={"retry": True})
    running.start()
    assert w.db.entered.wait(10)
    begin = w._dirty_chats().begin_round

    def waited(wait=0.0):
        assert wait == chats_store.FLUSH_ROUND_WAIT_SECONDS
        gate, w.db.gate = w.db.gate, None
        real_restore = w._dirty_chats().restore

        def restore(*args):                             # the lock goes away after the failure
            real_restore(*args)
            w.db.error = None

        w._dirty_chats().restore = restore
        gate.set()
        return begin(wait)

    w._dirty_chats().begin_round = waited
    w._flush_pending_debounced_saves()
    running.join(10)
    assert sorted(jid for jid, _ in w.db.written) == jids
    assert not w._dirty_chats().pending()
    assert [t for t in live(fake_timers) if t.kwargs.get("retry")] == []     # leaving: no retry


def test_the_exit_waits_longer_than_sqlite_waits_for_a_lock():
    """Leaving earlier closes the database on a write that was about to end. At a
    Windows session end the last saves have 8 s in all, so that wait is shorter."""
    from core import database
    from main_window.window_lifecycle import WindowLifecycleMixin as Exit
    assert chats_store.FLUSH_ROUND_WAIT_SECONDS > database.BUSY_TIMEOUT_MS / 1000
    assert chats_store.SESSION_END_ROUND_WAIT_SECONDS < Exit._EXIT_HARD_DEADLINE_SECONDS


def test_a_failed_exit_flush_arms_no_retry(fake_timers):
    jid = "a@s.whatsapp.net"
    w = Window(RecordingDb())
    w._shutting_down = True
    w.db.error = sqlite3.OperationalError("database is locked")
    w.chats[jid] = chat(jid)
    w._dirty_chats().mark(jid)
    w._flush_pending_debounced_saves()
    assert fake_timers == [] and w._dirty_chats().pending()
    w._shutting_down = False                            # Windows called the shutdown off
    w.db.error = None
    chats_store.resume_owed_saves(w)
    fake_timers[-1].target()
    assert [j for j, _ in w.db.written] == [jid]
    chats_store.resume_owed_saves(w)                    # nothing owed: nothing armed
    assert len(fake_timers) == 1


def test_a_request_made_as_a_round_ends_is_not_erased():
    dirty = DirtyChats()
    assert dirty.begin_round()

    class Asked(threading.Event):
        def is_set(self):                               # another thread asks right after the reading
            before = super().is_set()
            self.set()
            return before

    dirty._asked = Asked()
    assert dirty.end_round() is False
    assert threading.Event.is_set(dirty._asked)


def test_the_exit_flush_gives_up_on_a_round_that_never_ends(fake_timers):
    w = Window(RecordingDb())
    assert w._dirty_chats().begin_round()               # held by a round that is stuck
    w._dirty_chats().mark("a@s.whatsapp.net")
    w._flush_pending_debounced_saves(0.05)
    assert w.db.written == []


def test_the_exit_flush_writes_what_is_owed_with_no_timer_left(fake_timers):
    jid = "a@s.whatsapp.net"
    w = Window(RecordingDb())
    w.chats[jid] = chat(jid)
    w._dirty_chats().mark(jid)
    assert w._save_timer is None
    w._flush_pending_debounced_saves()
    assert [j for j, _ in w.db.written] == [jid]


# ── a chat that can never be written ─────────────────────────────────────────

def test_a_chat_that_cannot_be_encoded_does_not_use_up_the_retries_of_the_others(real_db, no_timers):
    bad, good = "bad@s.whatsapp.net", "good@s.whatsapp.net"
    w = Window(FlakyDb(real_db))
    w.chats[bad] = chat(bad, "half " + chr(0xD83D))
    w._dirty_chats().mark(bad)
    w._do_save()
    assert no_timers == [] and w._dirty_chats().pending()   # kept, but not tried in a loop
    before = w.db.calls
    w.chats[good] = chat(good, "Ana")
    w._dirty_chats().mark(good)
    w.db.fail = 1                                           # a short lock
    w._do_save()
    assert no_timers == [RETRY_DELAYS[0]] and w.db.calls == before + 1
    w._do_save(retry=True)
    assert stored(real_db, good)["name"] == "Ana"
    w.chats[bad] = chat(bad, "mended")                      # its own next change writes it
    w._dirty_chats().mark(bad)
    w._do_save()
    assert stored(real_db, bad)["name"] == "mended" and not w._dirty_chats().pending()


def test_the_exit_tries_a_refused_chat_once_more(no_timers):
    jid = "a@s.whatsapp.net"
    w = Window(RecordingDb())
    w.chats[jid] = chat(jid)
    w._dirty_chats().park({jid})
    w._do_save()
    assert w.db.written == []
    w._flush_pending_debounced_saves()
    assert [j for j, _ in w.db.written] == [jid]


# ── a chat that moves to another address, and data that is wiped ─────────────

class RenamingWindow(Window):
    deduplicate_chats = ChatsStoreMixin.deduplicate_chats
    _merge_lid_into_phone = IdentityMixin._merge_lid_into_phone
    _find_alt_jid_from_messages = lambda self, chat_: None
    _normalize_jid = lambda self, jid: jid.replace("@c.us", "@s.whatsapp.net")
    _get_my_jid = lambda self: ""
    my_jid = ""

    def __init__(self, db):
        super().__init__(db)
        self._lid_to_phone, self._phone_to_lid, self._pending_lid_inserts = {}, {}, {}


@pytest.mark.parametrize("phone_known_before", [False, True])
def test_a_failed_save_follows_the_chat_from_its_lid_to_its_number(real_db, no_timers, phone_known_before):
    lid, phone = "111@lid", "5511988887777@s.whatsapp.net"
    real_db.upsert_chat(lid, chat(lid, "old", 3))
    w = RenamingWindow(FlakyDb(real_db, fail=1))
    w.db.merge_or_rename_chat = real_db.merge_or_rename_chat
    w.chats[lid] = chat(lid, "new", 0)
    if phone_known_before:
        w.chats[phone] = chat(phone, "new", 0)
    w._dirty_chats().mark(lid)
    w._do_save()                                            # locked
    w._lid_to_phone[lid] = phone
    w.deduplicate_chats(w.chats)
    assert list(w.chats) == [phone]
    w._do_save(retry=True)
    saved = stored(real_db, phone)
    assert saved["name"] == "new" and saved["unreadCount"] == 0
    assert stored(real_db, lid) is None and not w._dirty_chats().pending()


def test_the_other_rekeys_take_the_mark_along(no_timers):
    w = RenamingWindow(RecordingDb())
    w.db.merge_or_rename_chat = lambda old, new: None
    w.chats["1@c.us"] = chat("1@c.us")
    w.chats["stale@g.us"] = chat("120@g.us")               # key that drifted from its own id
    w._dirty_chats().mark_many(["1@c.us", "stale@g.us"])
    w.deduplicate_chats(w.chats)
    assert w._dirty_chats().take()[0] == {"1@s.whatsapp.net", "120@g.us"}


@pytest.mark.parametrize("other", ["5511988887777@g.us", "551188887777@s.whatsapp.net"])
def test_a_second_copy_of_the_self_chat_takes_the_mark_along(no_timers, other):
    """Passes 0 and 0b: a group made of our own digits, and our number's other form."""
    me = "5511988887777@s.whatsapp.net"
    w = RenamingWindow(RecordingDb())
    w.db.merge_or_rename_chat = lambda old, new: None
    w.my_jid = me
    w._is_self_jid = lambda jid: jid in (me, "551188887777@s.whatsapp.net")
    w._phone_digits_equivalent = lambda a, b: a == b
    w.chats[me], w.chats[other] = chat(me), chat(other)
    w._dirty_chats().mark(other)
    w.deduplicate_chats(w.chats)
    assert list(w.chats) == [me] and w._dirty_chats().take()[0] == {me}


@pytest.mark.parametrize("entry", ["local delete", "remote delete"])
def test_a_chat_row_written_directly_stays_owed_when_that_fails(fake_timers, entry):
    from types import SimpleNamespace
    from main_window.chat_list import ChatListMixin
    from main_window.message_events import MessageEventsMixin
    jid = "a@s.whatsapp.net"
    w = Window(RecordingDb())
    w.db.error = sqlite3.OperationalError("database is locked")
    message = {"key": {"id": "M"}, "message": {"conversation": "x"}, "messageTimestamp": 1}
    w.chats[jid] = chat(jid) | {"lastMessage": message,
                                "messages": {"messages": {"records": [message]}}}
    if entry == "local delete":
        w._counts_as_last_message = lambda m: True
        ChatListMixin._recompute_chat_last_message(w, jid)
    else:
        w._normalize_jid = lambda j: j
        w._msg_bg_executor = SimpleNamespace(submit=lambda fn: fn())
        MessageEventsMixin._revoke_stored_copies(w, jid, "M", {"protocolMessage": {}})
    assert w.db.written == [] and w._dirty_chats().pending()
    w.db.error = None
    fake_timers[-1].target()
    assert [j for j, _ in w.db.written] == [jid]


def test_the_live_merge_of_a_lid_takes_the_mark_along(no_timers):
    lid, phone = "111@lid", "5511988887777@s.whatsapp.net"
    w = RenamingWindow(RecordingDb())
    w.db.merge_or_rename_chat = lambda old, new: None
    w.chats[lid] = chat(lid)
    w._lid_to_phone[lid] = phone
    w._dirty_chats().mark(lid)
    w._merge_lid_into_phone(lid, phone)
    assert w._dirty_chats().take()[0] == {phone}


def test_a_round_that_took_the_old_address_still_leaves_the_new_one_marked():
    dirty = DirtyChats()
    dirty.mark("111@lid")
    dirty.take()                                            # in a round's hands
    dirty.rename("111@lid", "1@s.whatsapp.net")
    assert dirty.take()[0] == {"1@s.whatsapp.net"}


def test_wiping_the_local_data_discards_the_waiting_saves_before_the_chats(monkeypatch):
    """The real clear_local_data(), stopped right after the step under test."""
    from collections import defaultdict
    from contextlib import nullcontext

    class Stop(Exception):
        pass

    class W(Window):
        clear_local_data = ChatsStoreMixin.clear_local_data
        _backfill_state_guard = lambda self: nullcontext()
        _persist_backfill_pending_state = _persist_history_gap_jids = lambda self: None
        _persist_message_retry_jids = lambda self: None

        @property
        def _lid_mapping_lock(self):
            raise Stop

    w = W(None)
    for name in ("_chats_awaiting_messages", "_partial_history_counts", "_history_gap_jids",
                 "_message_retry_jids", "_sync_failed_chats", "_delta_unsatisfied_chats",
                 "_delta_unsatisfied_attempts", "_absent_chats", "_absent_chat_attempts"):
        setattr(w, name, defaultdict(int))
    w._sync_failures_lock = threading.Lock()
    monkeypatch.setattr(chats_store, "forget_early_live_events", lambda window: None)
    w.chats["a@s.whatsapp.net"] = chat("a@s.whatsapp.net")
    w._dirty_chats().mark("a@s.whatsapp.net")
    w._dirty_chats().park({"b@s.whatsapp.net"})
    timer = w._save_timer = FakeTimer(9, None)
    with pytest.raises(Stop):
        w.clear_local_data()
    assert w.chats == {} and timer.cancelled and not w._dirty_chats().pending()
