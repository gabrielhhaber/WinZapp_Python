"""Database work at startup that the window waited for.

The log of a 389-chat account showed three database calls on the UI thread
before the window appeared: the misfiled-group repair (956 ms), the chat
load (520 ms) and a contacts write (266 ms). The repair is a migration for
data from before #1039 and ran on every launch; it now remembers when it has
nothing left to do. The contacts writes go to the ordered writer and write
what memory holds when they run, never an older record.
"""

import threading
import time

from core import misfiled_group_repair
from core.ordered_writer import OrderedWriter
from main_window.contacts import ContactsMixin
from main_window.identity import current_contacts


class _Db:
    def __init__(self, mark=None, moved=({}, {}), fail_read=False):
        self.meta = {} if mark is None else {misfiled_group_repair.DONE_KEY: mark}
        self.moved = moved
        self.fail_read = fail_read
        self.repairs = 0

    def get_metadata(self, key, default=None):
        if self.fail_read:
            raise OSError("database is locked")
        return self.meta.get(key, default)

    def set_metadata(self, key, value):
        self.meta[key] = value

    def return_misfiled_group_messages(self):
        self.repairs += 1
        return self.moved


class _Window:
    def __init__(self, db, merged=False):
        self.db = db
        if merged:
            self._account_merged_this_start = True


class TestTheRepairRemembersItIsDone:
    def test_a_clean_run_writes_the_mark(self):
        db = _Db()
        assert misfiled_group_repair.run_at_startup(_Window(db)) == ({}, {})
        assert db.repairs == 1 and db.meta[misfiled_group_repair.DONE_KEY] == "1"

    def test_with_the_mark_the_scan_is_skipped(self):
        db = _Db(mark="1")
        assert misfiled_group_repair.run_at_startup(_Window(db)) == ({}, {})
        assert db.repairs == 0

    def test_a_run_that_moved_rows_does_not_write_it(self):
        db = _Db(moved=({"a@s.whatsapp.net": 2}, {"1-2@g.us": 2}))
        misfiled_group_repair.run_at_startup(_Window(db))
        assert misfiled_group_repair.DONE_KEY not in db.meta

    def test_a_merged_copy_runs_it_again(self):
        db = _Db(mark="1")
        misfiled_group_repair.run_at_startup(_Window(db, merged=True))
        assert db.repairs == 1

    def test_an_unreadable_mark_runs_it(self):
        db = _Db(mark="1", fail_read=True)
        misfiled_group_repair.run_at_startup(_Window(db))
        assert db.repairs == 1

    def test_the_merge_sets_the_flag(self):
        import inspect

        from main_window.account_merge_ui import AccountMergeMixin
        src = inspect.getsource(AccountMergeMixin._run_account_merge)
        assert "self._account_merged_this_start = True" in src


def test_current_contacts_reads_memory_now():
    owner = type("O", (), {})()
    owner.contacts = {"a": {"name": "old"}}
    assert current_contacts(owner, ["a", "gone"]) == {"a": {"name": "old"}}
    owner.contacts["a"] = {"name": "new"}
    assert current_contacts(owner, {"a": None}) == {"a": {"name": "new"}}


class _ContactsDb:
    def __init__(self, release):
        self.release = release
        self.written = []

    def upsert_contacts_batch(self, contacts):
        self.release.wait(5)
        self.written.append(dict(contacts))


class _Host:
    _clean_contacts_cached = ContactsMixin._clean_contacts_cached

    def __init__(self, db):
        self.db = db
        self.contacts = {"a@s.whatsapp.net": {"name": "~", "pushName": "Ana"}}
        self._identity_writer = OrderedWriter("identity-db-writes")

    def _is_bad_contact_name(self, value):
        return value == "~"


def test_cleaned_contacts_are_written_off_the_ui_thread_with_the_newest_record():
    release = threading.Event()
    db = _ContactsDb(release)
    host = _Host(db)
    started = time.monotonic()
    host._clean_contacts_cached()
    assert time.monotonic() - started < 0.5          # the window did not wait
    # A sync puts a newer record in memory before the write runs.
    host.contacts["a@s.whatsapp.net"] = {"name": "Ana Souza"}
    release.set()
    assert host._identity_writer.drain(5)
    assert db.written == [{"a@s.whatsapp.net": {"name": "Ana Souza"}}]
