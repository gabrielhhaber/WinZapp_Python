"""Server-event database changes: off the window's thread, in order, durable.

A slow or failing database is simulated with stubs and gates; nothing real is
opened except a temporary database, and no window is created.
"""
import threading
import time
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from core import remote_chat_clear as rcc
from core import remote_message_delete as rmd
from core import remote_profile_picture as rpp
from core.ordered_db_writes import (
    OrderedDbWrites, Tombstone, hide_pending_deletes, pending_snapshot)
from core.server_event_journal import (
    Journal, apply_op, op_clear, op_delete_message, op_edit_events)

JID = "5511999990000@s.whatsapp.net"


def _msg(mid, ts):
    return {"key": {"id": mid}, "messageTimestamp": ts}


class _Db:
    """A synthetic database: records what ran, can be slow or broken."""

    def __init__(self):
        self.calls, self.gate, self.fail = [], None, None
        self.threads = []

    def _rec(self, *call):
        if self.gate is not None:
            self.gate.wait(5)
        if self.fail is not None:
            raise self.fail
        self.calls.append(call)
        self.threads.append(threading.current_thread().name)

    def delete_message(self, jid, mid):
        self._rec("delete_message", jid, mid)

    def delete_chat_messages_through(self, jid, before, ids, keep):
        self._rec("through", jid, before, list(ids), list(keep))


@pytest.fixture
def key():
    return Fernet.generate_key()


@pytest.fixture
def journal(tmp_path, key):
    return Journal(lambda: str(tmp_path / "journal.bin"), lambda: Fernet(key))


def _writer(db, journal=None):
    return OrderedDbWrites(get_db=lambda: db, journal=journal)


# -- order, speed, failure -----------------------------------------------------

def test_changes_run_in_the_order_they_arrived_and_off_this_thread():
    db = _Db()
    writer = _writer(db)
    for mid in ("a", "b", "c"):
        writer.submit_op(op_delete_message([JID], mid))
    assert writer.wait_for_pending(3)
    assert [c[2] for c in db.calls] == ["a", "b", "c"]
    assert threading.current_thread().name not in db.threads


def test_submit_returns_at_once_while_the_database_is_stuck():
    db = _Db()
    db.gate = threading.Event()
    writer = _writer(db)
    started = time.monotonic()
    writer.submit_op(op_delete_message([JID], "a"))
    assert time.monotonic() - started < 0.5
    assert writer.has_pending()
    db.gate.set()
    assert writer.wait_for_pending(3)


def test_a_failed_change_is_logged_by_type_only_and_retried_before_the_next(caplog):
    db = _Db()
    db.fail = OSError("5511999990000 secret")
    writer = _writer(db)
    writer.submit_op(op_delete_message([JID], "a"))
    assert writer.wait_for_pending(3)
    assert writer.failures == 1 and writer.unfinished() == 1
    assert "5511999990000" not in caplog.text and "secret" not in caplog.text
    db.fail = None
    writer.submit_op(op_delete_message([JID], "b"))
    assert writer.wait_for_pending(3)
    assert [c[2] for c in db.calls] == ["a", "b"]       # the failed one went first
    assert writer.unfinished() == 0


def test_a_change_that_keeps_failing_gives_up_for_this_run_but_stays_unfinished():
    db = _Db()
    db.fail = OSError("down")
    writer = _writer(db)
    for _ in range(12):
        writer.submit_op(op_delete_message([JID], "a"))
        writer.wait_for_pending(3)
    assert writer.unfinished() >= 1                     # never silently dropped


# -- what a read sees ----------------------------------------------------------

def test_a_read_never_waits_and_drops_what_an_unfinished_change_will_remove():
    db = _Db()
    db.gate = threading.Event()
    writer = _writer(db)
    mw = SimpleNamespace(_server_event_writes=writer)
    writer.submit_op(op_delete_message([JID], "m1"))
    started = time.monotonic()
    snap = pending_snapshot(mw)
    page = [_msg("m1", 5), _msg("m2", 6)]
    assert [m["key"]["id"] for m in hide_pending_deletes(snap, JID, page)] == ["m2"]
    assert hide_pending_deletes(snap, "other@s.whatsapp.net", page) == page
    assert time.monotonic() - started < 0.3
    db.gate.set()
    assert writer.wait_for_pending(3)
    assert pending_snapshot(mw) == ()


def test_a_snapshot_taken_before_the_change_finished_still_hides_the_row():
    db = _Db()
    db.gate = threading.Event()
    writer = _writer(db)
    writer.submit_op(op_delete_message([JID], "m1"))
    snap = writer.snapshot()
    db.gate.set()
    assert writer.wait_for_pending(3)
    assert hide_pending_deletes(snap, JID, [_msg("m1", 5)]) == []


def test_a_failed_change_keeps_hiding_its_rows_for_the_session():
    db = _Db()
    db.fail = OSError("down")
    writer = _writer(db)
    writer.submit_op(op_delete_message([JID], "m1"))
    writer.wait_for_pending(3)
    page = [_msg("m1", 5), _msg("m2", 6)]
    assert [m["key"]["id"] for m in
            hide_pending_deletes(writer.snapshot(), JID, page)] == ["m2"]


def test_a_clear_tombstone_hides_older_rows_but_not_the_kept_or_the_newer():
    t = Tombstone([JID], ["x"], before=200, keep=["starred"])
    assert t.hides(JID, _msg("old", 100))
    assert t.hides(JID, _msg("x", 999))
    assert not t.hides(JID, _msg("starred", 100))
    assert not t.hides(JID, _msg("edge", 200))      # the cutoff's own second
    assert not t.hides(JID, _msg("new", 300))
    assert not t.hides("other@s.whatsapp.net", _msg("old", 100))


# -- closing: bounded, and nothing is lost --------------------------------------

def test_close_drains_a_short_queue():
    db = _Db()
    writer = _writer(db)
    writer.submit_op(op_delete_message([JID], "a"))
    assert writer.close(timeout=3)
    assert [c[2] for c in db.calls] == ["a"]


def test_close_with_a_stuck_database_returns_and_leaves_the_change_in_the_journal(journal):
    db = _Db()
    db.gate = threading.Event()
    writer = _writer(db, journal)
    writer.submit_op(op_delete_message([JID], "a"))
    writer.submit_op(op_delete_message([JID], "b"))
    started = time.monotonic()
    assert writer.close(timeout=0.3) is False
    assert time.monotonic() - started < 2
    assert writer.unfinished() == 2
    assert [op["mid"] for _, op in journal.pending()] == ["a", "b"]
    db.gate.set()


def test_after_close_a_change_is_only_journaled_never_run(journal):
    db = _Db()
    writer = _writer(db, journal)
    writer.close(timeout=0.1)
    writer.submit_op(op_delete_message([JID], "late"))
    assert db.calls == []
    assert [op["mid"] for _, op in journal.pending()] == ["late"]
    assert pending_snapshot(SimpleNamespace(_server_event_writes=writer))


def test_what_one_run_left_the_next_run_applies_in_order(tmp_path, key):
    def make():
        return Journal(lambda: str(tmp_path / "j.bin"), lambda: Fernet(key))

    first = _Db()
    first.gate = threading.Event()
    w1 = _writer(first, make())
    w1.submit_op(op_delete_message([JID], "a"))
    w1.submit_op(op_clear(JID, 200, ["x"], ["k"]))
    w1.close(timeout=0.2)

    second = _Db()
    w2 = _writer(second, make())                      # the next start
    assert w2.adopt_journal() == 2
    assert w2.snapshot()                              # reads hide it meanwhile
    assert w2.wait_for_pending(3)
    assert [c[0] for c in second.calls] == ["delete_message", "through"]
    assert make().pending() == []                     # done: the file is emptied
    first.gate.set()


def test_a_corrupt_or_foreign_journal_line_is_skipped(tmp_path, key):
    path = tmp_path / "j.bin"
    journal = Journal(lambda: str(path), lambda: Fernet(key))
    journal.append(op_delete_message([JID], "good"))
    with open(path, "ab") as handle:
        handle.write(b"not encrypted at all\n")
        handle.write(Fernet(Fernet.generate_key()).encrypt(b'{"s":1,"op":{}}') + b"\n")
    assert [op["mid"] for _, op in journal.pending()] == ["good"]


def test_a_new_change_never_empties_what_an_earlier_run_left(tmp_path, key):
    def make():
        return Journal(lambda: str(tmp_path / "j.bin"), lambda: Fernet(key))

    earlier = make()
    earlier.append(op_delete_message([JID], "from-the-crashed-run"))
    now = make()                      # the next start: adoption has not run yet
    seq = now.append(op_delete_message([JID], "new"))
    now.mark_done(seq)                # would have emptied the file before
    assert [op["mid"] for _, op in make().pending()] == ["from-the-crashed-run"]


def test_a_record_cut_short_by_a_crash_does_not_swallow_the_next(tmp_path, key):
    path = tmp_path / "j.bin"
    first = Journal(lambda: str(path), lambda: Fernet(key))
    first.append(op_delete_message([JID], "kept"))
    with open(path, "ab") as handle:
        handle.write(b"gAAAA-cut-short")          # no end of line: the process died here
    second = Journal(lambda: str(path), lambda: Fernet(key))
    second.append(op_delete_message([JID], "after"))
    assert [op["mid"] for _, op in Journal(lambda: str(path), lambda: Fernet(key)).pending()] \
        == ["kept", "after"]


def test_a_change_that_can_never_run_is_dropped_not_replayed_forever(tmp_path, key):
    path = tmp_path / "j.bin"
    journal = Journal(lambda: str(path), lambda: Fernet(key))
    db = _Db()
    writer = _writer(db, journal)
    writer.submit_op({"k": "no-such-change"})
    writer.submit_op(op_delete_message([JID], "a"))
    assert writer.wait_for_pending(3)
    assert writer.unfinished() == 0
    assert [c[2] for c in db.calls] == ["a"]
    assert Journal(lambda: str(path), lambda: Fernet(key)).pending() == []


def test_another_accounts_changes_are_never_applied(tmp_path, key):
    path = str(tmp_path / "j.bin")
    mine = Journal(lambda: path, lambda: Fernet(key), lambda: "account-a")
    theirs = Journal(lambda: path, lambda: Fernet(key), lambda: "account-b")
    mine.append(op_delete_message([JID], "a-only"))
    theirs.append(op_delete_message([JID], "b-only"))
    assert [op["mid"] for _, op in Journal(lambda: path, lambda: Fernet(key), lambda: "account-a").pending()] == ["a-only"]
    assert [op["mid"] for _, op in Journal(lambda: path, lambda: Fernet(key), lambda: "account-b").pending()] == ["b-only"]
    assert Journal(lambda: path, lambda: Fernet(key), lambda: "account-c").pending() == []


def test_a_journal_of_another_key_is_ignored(tmp_path, key):
    path = str(tmp_path / "j.bin")
    Journal(lambda: path, lambda: Fernet(Fernet.generate_key())).append(op_delete_message([JID], "x"))
    assert Journal(lambda: path, lambda: Fernet(key)).pending() == []


def test_the_journal_holds_no_readable_ids(tmp_path, key):
    journal = Journal(lambda: str(tmp_path / "j.bin"), lambda: Fernet(key))
    journal.append(op_delete_message([JID], "SECRETID"))
    raw = (tmp_path / "j.bin").read_bytes()
    assert b"SECRETID" not in raw and b"5511999990000" not in raw


def test_a_journal_that_cannot_be_written_does_not_stop_the_change():
    def broken_path():
        raise OSError("disk full")

    db = _Db()
    writer = _writer(db, Journal(broken_path, lambda: Fernet(Fernet.generate_key())))
    writer.submit_op(op_delete_message([JID], "a"))
    assert writer.wait_for_pending(3)
    assert [c[2] for c in db.calls] == ["a"]


def test_without_a_writer_the_change_is_applied_inline_and_errors_are_swallowed():
    from core.ordered_db_writes import submit_db_write
    db = _Db()
    submit_db_write(SimpleNamespace(db=db), op_delete_message([JID], "a"))
    assert [c[2] for c in db.calls] == ["a"]
    db.fail = OSError("x")
    submit_db_write(SimpleNamespace(db=db), op_delete_message([JID], "b"))


def test_shutdown_drains_the_writer_before_the_database_closes():
    import inspect
    from main_window.window_lifecycle import WindowLifecycleMixin
    src = inspect.getsource(WindowLifecycleMixin)
    assert src.index("_server_event_writes") < src.index("self.db.close()")


def test_a_window_that_just_opened_its_database_finishes_the_changes_of_the_last_run(
        tmp_path, key, monkeypatch):
    """Nothing gave the window a writer before the journal was asked for, and
    the AttributeError was only a line in the log: a message deleted on the
    phone while WinZapp was closing came back, for good."""
    from core import ordered_db_writes
    path = tmp_path / "server_event_journal.bin"
    monkeypatch.setattr(ordered_db_writes, "data_path", lambda name: str(tmp_path / name))
    account = lambda: "account-a"
    Journal(lambda: str(path), lambda: Fernet(key), account).append(op_delete_message([JID], "a"))
    db = _Db()
    db.gate = threading.Event()
    window = SimpleNamespace(db=db, key=key, account_id="account-a")
    ordered_db_writes.start_server_event_writes(window)
    writer = window._server_event_writes
    assert pending_snapshot(window)                   # hidden from the first read on
    ordered_db_writes.start_server_event_writes(window)
    assert window._server_event_writes is writer      # and queued once
    db.gate.set()
    assert writer.wait_for_pending(3)
    assert [c[2] for c in db.calls] == ["a"]
    assert Journal(lambda: str(path), lambda: Fernet(key), account).pending() == []


def test_a_journal_that_cannot_be_read_leaves_a_working_writer(key, monkeypatch):
    from core import ordered_db_writes

    def fail(_self):
        raise OSError("x")
    monkeypatch.setattr(ordered_db_writes.OrderedDbWrites, "adopt_journal", fail)
    window = SimpleNamespace(db=_Db(), key=key)
    ordered_db_writes.start_server_event_writes(window)
    assert window._server_event_writes.wait_for_pending(1)


def test_no_other_place_gives_the_window_a_writer():
    """A second one would take the place of the first, whose waiting deletes
    reads would stop hiding."""
    import ast
    from pathlib import Path
    client = Path(__file__).resolve().parent.parent / "client"
    files = [client / "main.py", *(client / "main_window").glob("*.py"), *(client / "core").glob("*.py")]
    assert [path.name for path in files
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Attribute) and node.attr == "_server_event_writes"
            and isinstance(node.ctx, ast.Store)] == ["ordered_db_writes.py"]


def test_startup_gives_the_window_its_writer_right_after_the_database_opens():
    import inspect
    from main_window import sync
    text = inspect.getsource(sync)
    assert text.index("DatabaseBridge(data_path") < text.index("start_server_event_writes(self)")


def test_page_reads_take_the_snapshot_before_reading_and_never_wait():
    import inspect
    from ui.conversation_panel.conversation_navigation import ConversationNavigationMixin as N
    from ui.conversation_panel.history_loading import HistoryLoadingMixin as H
    for func in (N._load_conversation_page_from_db, H._load_older_messages):
        text = inspect.getsource(func)
        assert "wait_for" not in text
        assert text.index("pending_snapshot") < text.index("get_messages")


# -- the handlers ----------------------------------------------------------------

def _window(db, writer=None):
    chat = {"remoteJid": JID, "t": 300, "unreadCount": 1,
            "messages": {"messages": {"records": [_msg("a", 100), _msg("n", 300)]}}}
    calls = []
    return SimpleNamespace(
        chats={JID: chat}, settings={}, db=db, calls=calls, contacts={},
        _server_event_writes=writer or _writer(db),
        _normalize_jid=lambda j: j.replace("@c.us", "@s.whatsapp.net"),
        save_settings=lambda: None, _recompute_chat_last_message=lambda j, persist=True: None,
        _schedule_save=lambda dirty_jid=None: calls.append(("save", dirty_jid)),
        _schedule_set_chats=lambda: calls.append("set_chats"),
        _refresh_open_conversation_after_sync=lambda j, c: None,
        conversations_panel=None, _shutting_down=False,
        _lid_to_phone={}, _phone_to_lid={}), chat


def test_a_clear_does_not_wait_for_a_stuck_database():
    db = _Db()
    db.gate = threading.Event()
    mw, chat = _window(db)
    started = time.monotonic()
    assert rcc.apply_remote_clear(mw, JID, 200, True)
    assert time.monotonic() - started < 0.5
    assert [m["key"]["id"] for m in chat["messages"]["messages"]["records"]] == ["n"]
    db.gate.set()
    assert mw._server_event_writes.wait_for_pending(3)
    (call,) = db.calls
    assert call[:3] == ("through", JID, 200) and call[3] == ["a"] and call[4] == ["n"]


def test_a_message_in_the_cutoff_second_that_arrives_after_the_event_survives(tmp_path):
    from core.database_bridge import DatabaseBridge
    real = DatabaseBridge(str(tmp_path / "t.db"), Fernet.generate_key())
    try:
        for mid, ts in (("old", 100), ("starred", 100), ("seen", 200), ("new", 300)):
            real.insert_message(JID, _msg(mid, ts))
        real.delete_chat_messages_through(JID, 200, ["seen"], ["starred"])
        real.insert_message(JID, _msg("late", 200))     # arrives after the event
        left = {m["key"]["id"] for m in real.get_messages(JID, limit=10)}
        assert left == {"starred", "new", "late"}
    finally:
        real.close()


def test_a_message_deleted_elsewhere_is_removed_under_every_alias_later():
    db = _Db()
    db.gate = threading.Event()
    mw, chat = _window(db)
    mw._lid_to_phone = {"777@lid": JID}
    rmd.apply_message_deleted(mw, JID, "a")
    assert [m["key"]["id"] for m in chat["messages"]["messages"]["records"]] == ["n"]
    assert db.calls == []
    db.gate.set()
    assert mw._server_event_writes.wait_for_pending(3)
    assert db.calls and all(c[0] == "delete_message" and c[2] == "a" for c in db.calls)


def test_two_deletes_reach_the_database_in_event_order():
    db = _Db()
    mw, _chat = _window(db)
    rmd.apply_message_deleted(mw, JID, "a")
    rmd.apply_message_deleted(mw, JID, "n")
    assert mw._server_event_writes.wait_for_pending(3)
    ids = [c[2] for c in db.calls]
    assert ids.index("a") < ids.index("n")


def test_concurrent_events_from_several_threads_all_arrive():
    db = _Db()
    mw, _chat = _window(db)
    threads = [threading.Thread(target=rmd.apply_message_deleted, args=(mw, JID, f"m{i}"))
               for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert mw._server_event_writes.wait_for_pending(5)
    assert {c[2] for c in db.calls} == {f"m{i}" for i in range(20)}


def test_a_picture_change_queues_the_contact_with_its_observed_before():
    queued = []
    db = SimpleNamespace(queue_contacts=lambda changed, previous: queued.append((changed, previous)))
    mw, _ = _window(db)
    mw.contacts = {JID: {"remoteJid": JID, "profilePicUrl": "http://x"}}
    rpp.apply_picture_changed(mw, JID)
    (changed, previous), = queued
    assert changed[JID]["profilePicUrl"] == "" and previous[JID]["profilePicUrl"] == "http://x"
    assert mw.contacts[JID]["profilePicUrl"] == ""


def test_an_edit_event_cleanup_is_one_journaled_change():
    op = op_edit_events([(JID, ["e1", "e2"])])
    db = _Db()
    writer = _writer(db)
    writer.submit_op(op)
    assert writer.wait_for_pending(3)
    assert [c[2] for c in db.calls] == ["e1", "e2"]


# -- lifecycle: repeating the action must not make anything grow ----------------

def test_a_thousand_changes_leave_no_thread_entry_or_tombstone_behind(journal):
    db = _Db()
    writer = _writer(db, journal)
    threads_before = threading.active_count()
    for n in range(1000):
        writer.submit_op(op_delete_message([JID], f"m{n}"))
    assert writer.wait_for_pending(30)
    assert writer.unfinished() == 0 and writer.snapshot() == ()
    assert len(db.calls) == 1000
    assert threading.active_count() <= threads_before + 1      # the one writer thread
    assert journal.pending() == []


def test_failing_changes_stay_bounded_and_are_all_kept_for_the_next_start(journal):
    db = _Db()
    db.fail = OSError("down")
    writer = _writer(db, journal)
    for n in range(50):
        writer.submit_op(op_delete_message([JID], f"m{n}"))
    assert writer.wait_for_pending(30)
    assert writer.unfinished() == 50                # not dropped, not duplicated
    assert len(journal.pending()) == 50
    assert len(writer._retry) <= 50                 # the retry list cannot grow past them


def test_closing_during_activity_loses_nothing(journal):
    db = _Db()
    db.gate = threading.Event()
    writer = _writer(db, journal)
    for n in range(20):
        writer.submit_op(op_delete_message([JID], f"m{n}"))
    writer.close(timeout=0.2)
    assert sorted(op["mid"] for _, op in journal.pending()) == sorted(f"m{n}" for n in range(20))
    db.gate.set()


# -- the journal on a failing or full disk, and replays ------------------------------

class _FullDisk:
    """open() whose writes fail half way, as a full disk does."""
    def __init__(self, real_open, fail_after=10):
        self.real_open, self.fail_after, self.failing = real_open, fail_after, True

    def __call__(self, path, mode="r", *a, **k):
        handle = self.real_open(path, mode, *a, **k)
        if not (self.failing and "b" in mode and ("a" in mode or "w" in mode)):
            return handle
        owner = self

        class Half:
            def __enter__(s):
                return s

            def __exit__(s, *exc):
                handle.close()

            def write(s, data):
                handle.write(data[:owner.fail_after])
                handle.flush()
                raise OSError(28, "No space left on device")
        return Half()


def test_a_full_disk_keeps_the_change_running_but_not_durable(tmp_path, key, monkeypatch):
    import builtins
    path = tmp_path / "j.bin"
    journal = Journal(lambda: str(path), lambda: Fernet(key))
    db = _Db()
    writer = _writer(db, journal)
    monkeypatch.setattr(builtins, "open", _FullDisk(builtins.open))
    writer.submit_op(op_delete_message([JID], "no-space"))
    assert writer.wait_for_pending(3)
    monkeypatch.undo()
    assert [c[2] for c in db.calls] == ["no-space"]          # applied all the same
    assert journal.pending() == []                           # nothing durable, nothing broken


def test_a_write_cut_short_by_a_full_disk_does_not_swallow_the_next_record(tmp_path, key, monkeypatch):
    import builtins
    path = tmp_path / "j.bin"
    journal = Journal(lambda: str(path), lambda: Fernet(key))
    journal.append(op_delete_message([JID], "kept"))
    disk = _FullDisk(builtins.open)
    monkeypatch.setattr(builtins, "open", disk)
    assert journal.append(op_delete_message([JID], "cut-short")) is None
    disk.failing = False                                     # space is back
    assert journal.append(op_delete_message([JID], "after")) is not None
    monkeypatch.undo()
    assert [op["mid"] for _, op in Journal(lambda: str(path), lambda: Fernet(key)).pending()] \
        == ["kept", "after"]


def test_a_done_mark_that_could_not_be_written_replays_harmlessly(tmp_path, key, monkeypatch):
    import builtins
    path = tmp_path / "j.bin"
    journal = Journal(lambda: str(path), lambda: Fernet(key))
    first = journal.append(op_delete_message([JID], "a"))
    second = journal.append(op_delete_message([JID], "b"))
    monkeypatch.setattr(builtins, "open", _FullDisk(builtins.open))
    journal.mark_done(first)                                 # cannot be written
    monkeypatch.undo()
    db = _Db()
    writer = _writer(db, Journal(lambda: str(path), lambda: Fernet(key)))
    assert writer.adopt_journal() == 2                       # "a" runs again: a delete is idempotent
    assert writer.wait_for_pending(3)
    assert sorted(c[2] for c in db.calls) == ["a", "b"]
    assert second is not None


def test_a_crash_between_the_run_and_the_done_mark_runs_it_once_more_and_finishes(tmp_path, key):
    path = tmp_path / "j.bin"
    crashed = Journal(lambda: str(path), lambda: Fernet(key))
    crashed.append(op_delete_message([JID], "ran-but-not-marked"))
    for _ in range(2):                                       # the restart, twice in a row
        db = _Db()
        writer = _writer(db, Journal(lambda: str(path), lambda: Fernet(key)))
        writer.adopt_journal()
        assert writer.wait_for_pending(3)
    assert Journal(lambda: str(path), lambda: Fernet(key)).pending() == []


def test_the_same_change_twice_on_a_real_database_leaves_the_same_state(tmp_path, key):
    from core.database_bridge import DatabaseBridge
    real = DatabaseBridge(str(tmp_path / "t.db"), Fernet.generate_key())
    try:
        real.insert_message(JID, {"key": {"id": "x", "remoteJid": JID, "fromMe": False},
                                  "messageTimestamp": 100, "messageType": "conversation",
                                  "message": {"conversation": "a"}})
        for _ in range(2):
            apply_op(real, op_delete_message([JID], "x"))
            apply_op(real, op_clear(JID, 50, ["x"], []))
        assert real.get_message_by_id(JID, "x") is None
    finally:
        real.close()


def test_a_change_recorded_for_another_account_is_neither_applied_nor_lost(tmp_path, key):
    path = tmp_path / "j.bin"
    other = Journal(lambda: str(path), lambda: Fernet(key), lambda: "account-b")
    other.append(op_delete_message([JID], "belongs-to-b"))
    mine = Journal(lambda: str(path), lambda: Fernet(key), lambda: "account-a")
    db = _Db()
    writer = _writer(db, mine)
    assert writer.adopt_journal() == 0
    assert db.calls == []
    assert [op["mid"] for _, op in other.pending()] == ["belongs-to-b"]


# -- review fixes: what may drop a change, and what the journal may empty --------------

def test_only_the_shape_of_a_change_drops_it_a_database_error_is_retried(tmp_path, key):
    class Flaky(_Db):
        def delete_message(self, jid, mid):
            if not getattr(self, "failed_once", False):
                self.failed_once = True
                raise ValueError("a transient error from inside the database layer")
            super().delete_message(jid, mid)

    journal = Journal(lambda: str(tmp_path / "j.bin"), lambda: Fernet(key))
    db = Flaky()
    writer = _writer(db, journal)
    writer.submit_op(op_delete_message([JID], "kept-despite-the-error"))
    assert writer.wait_for_pending(5)
    assert db.calls == [] and writer.unfinished() == 1                 # not dropped
    assert [op["mid"] for _, op in journal.pending()] == ["kept-despite-the-error"]
    writer.submit_op(op_delete_message([JID], "next"))                 # retried before the next change
    assert writer.wait_for_pending(5)
    assert [c[2] for c in db.calls] == ["kept-despite-the-error", "next"]
    assert journal.pending() == []


@pytest.mark.parametrize("op", [
    {"k": "no-such-change"}, {"k": "clear", "jid": JID}, {"k": "delete_message", "mid": "x"},
    "not even a dict", None])
def test_an_unusable_change_is_recognised_by_its_shape(op):
    from core.server_event_journal import is_valid_op
    assert is_valid_op(op) is False


def test_a_good_change_is_valid():
    from core.server_event_journal import is_valid_op
    assert is_valid_op(op_delete_message([JID], "a")) and is_valid_op(op_clear(JID, 1, [], []))


def test_a_journal_that_could_not_be_read_is_never_emptied(tmp_path, key, monkeypatch):
    import builtins
    path = tmp_path / "j.bin"
    earlier = Journal(lambda: str(path), lambda: Fernet(key))
    earlier.append(op_delete_message([JID], "left-by-the-crashed-run"))
    real = builtins.open

    def locked(target, mode="r", *a, **k):
        if str(target) == str(path) and "r" in mode and "b" in mode and "+" not in mode:
            raise PermissionError(13, "locked by an antivirus scan")
        return real(target, mode, *a, **k)
    now = Journal(lambda: str(path), lambda: Fernet(key))
    monkeypatch.setattr(builtins, "open", locked)
    seq = now.append(op_delete_message([JID], "new"))
    now.mark_done(seq)                              # must not empty a file it could not read
    monkeypatch.undo()
    assert [op["mid"] for _, op in Journal(lambda: str(path), lambda: Fernet(key)).pending()] \
        == ["left-by-the-crashed-run"]


def test_a_journal_with_lines_it_cannot_use_is_not_emptied_either(tmp_path, key):
    path = tmp_path / "j.bin"
    foreign = Journal(lambda: str(path), lambda: Fernet(key), lambda: "account-b")
    foreign.append(op_delete_message([JID], "belongs-to-b"))
    mine = Journal(lambda: str(path), lambda: Fernet(key), lambda: "account-a")
    seq = mine.append(op_delete_message([JID], "mine"))
    mine.mark_done(seq)
    assert [op["mid"] for _, op in foreign.pending()] == ["belongs-to-b"]


def test_a_clear_naming_more_ids_than_sqlite_binds_in_one_statement_still_works(tmp_path):
    """1,500 named ids and 1,200 kept ones exceed what one statement could
    carry on older SQLite builds; the delete goes in chunks."""
    from core.database_bridge import DatabaseBridge
    real = DatabaseBridge(str(tmp_path / "t.db"), Fernet.generate_key())
    try:
        real.insert_messages_batch(JID, [_msg(f"m{i}", 1000 + i) for i in range(3000)])
        named = [f"m{i}" for i in range(1500)]
        kept = [f"m{i}" for i in range(300, 1500)]
        real.delete_chat_messages_through(JID, 0, named, kept)
        left = {m["key"]["id"] for m in real.get_messages(JID, limit=5000)}
        assert left == {f"m{i}" for i in range(300, 3000)}
    finally:
        real.close()


def test_older_history_of_another_jid_form_hides_a_delete_still_queued(monkeypatch):
    """The page of a chat's other JID form is read on a worker; a delete that
    was queued before the read must not bring its row back."""
    from ui.conversation_panel.history_loading import HistoryLoadingMixin as H
    alt = "152345678901234@lid"
    db = _Db()
    db.gate = threading.Event()
    writer = _writer(db)
    writer.submit_op(op_delete_message([alt], "gone"))
    assert writer.has_pending()

    class _List:
        def Freeze(self): pass
        def Thaw(self): pass
        def Focus(self, i): pass
        def Select(self, i, s): pass
        def EnsureVisible(self, i): pass

    merged = []
    rows = [_msg("kept", 50), _msg("gone", 60)]
    mw = SimpleNamespace(
        settings={"user_interface": {"messages_page_size": 50}},
        _server_event_writes=writer,
        db=SimpleNamespace(
            get_messages=lambda jid, limit=50, offset=0: rows if jid == alt else [],
            get_message_count=lambda jid: len(rows) if jid == alt else 0))
    panel = SimpleNamespace(
        conversation={"remoteJid": JID}, main_window=mw, messages_list=_List(),
        _all_sorted_messages=[], _sorted_messages=[], _messages_offset=0,
        _is_loading_more=False, _pinned_extra_history_ids=set(), _unread_sep_idx=-1,
        _history_storage_jid=lambda j: j, _history_storage_jids=lambda j: [JID, alt],
        _is_separator=lambda m: False, _is_displayable_message=lambda m: True,
        _deduplicate_messages=lambda msgs: (merged.append(list(msgs)), list(msgs))[1],
        _merge_history_into_records=lambda msgs: None,
        _remember_expanded_window=lambda: None, _recompute_unread_sep_idx=lambda: None,
        _sync_message_rows=lambda old, new, **kw: None,
        _extract_timestamp=lambda m: m.get("messageTimestamp", 0),
        _load_older_messages_from_server=lambda: merged.append("server"))
    monkeypatch.setattr("ui.conversation_panel.history_loading.wx.CallAfter",
                        lambda fn, *a: fn(*a))

    class _Inline:
        def __init__(self, target, **kw): self._t = target
        def start(self): self._t()

    monkeypatch.setattr("ui.conversation_panel.history_loading.threading.Thread", _Inline)
    try:
        H._load_older_messages(panel)
    finally:
        db.gate.set()
        writer.wait_for_pending(3)
    ids = [m["key"]["id"] for batch in merged if batch != "server" for m in batch]
    assert "kept" in ids and "gone" not in ids
