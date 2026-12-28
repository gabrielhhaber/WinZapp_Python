"""History brought back by an import or a merge survives a delete that an
earlier run left in the journal, and what was deleted stays deleted
(core/leftover_deletes.py). Real journal, real database, the real importer and
the real merge."""
import os
import shutil
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from core import account_merge, leftover_deletes, ordered_db_writes, shared_history
from core.database_bridge import DatabaseBridge
from core.local_history_import import (
    LAST_IMPORT_FILE, SOURCE_IOS_FOLDER, ImportRequest, list_safety_backups, request_pending_import,
    undo_import_from_backup)
from core.server_event_journal import (
    Journal, op_clear, op_delete_chat, op_delete_message, op_delete_messages)
from main_window import account_merge_ui, local_history_import_ui
from tests.test_local_history_import_engine import _make_ios_fixture

JID = "5511988887777@s.whatsapp.net"        # the chat of the iOS fixture
OTHER = "5511900000009@s.whatsapp.net"
OLD = 1_600_000_000
#: What the fixture's backup has of that chat.
IMPORTED = ["BLOCKED-PIC", "EXISTING-ID", "NEW-VOICE"]


def _record(mid, when=OLD, jid=JID):
    return {"key": {"id": mid, "remoteJid": jid, "fromMe": False}, "messageTimestamp": when,
            "messageType": "conversation", "message": {"conversation": "x"}}


@pytest.fixture
def account(tmp_path, monkeypatch):
    folder = tmp_path / "account"
    folder.mkdir()

    def data_path(*parts):
        return os.path.join(str(folder), *parts)
    for module in (ordered_db_writes, account_merge_ui, local_history_import_ui):
        monkeypatch.setattr(module, "data_path", data_path)
    for module in (account_merge_ui, local_history_import_ui):
        monkeypatch.setattr(module.wx, "MessageBox", lambda *_a, **_kw: 0)
        monkeypatch.setattr(module.wx, "CallAfter", lambda *_a, **_kw: None)
    monkeypatch.setattr(local_history_import_ui, "_LocalImportProgressDialog", _Dialog)
    key = Fernet.generate_key()

    class Account(account_merge_ui.AccountMergeMixin, local_history_import_ui.LocalHistoryImportMixin):
        """One start after another of the same account."""
        app_name, account_id = "WinZapp", "account-a"
        i18n = SimpleNamespace(t=lambda name: name)

        def __init__(self):
            self.folder, self.key, self.spoken = str(folder), key, []
            self.speak_output = SimpleNamespace(output=self.spoken.append)

        def journal(self):
            return Journal(lambda: data_path("server_event_journal.bin"), lambda: Fernet(key),
                           lambda: self.account_id)

        def fill(self, *mids):
            self.on_database(lambda db: [db.insert_message(JID, _record(m)) for m in mids]
                             and db.upsert_chat(JID, {"remoteJid": JID, "t": OLD}))

        def on_database(self, work):
            db = DatabaseBridge(data_path("messages.db"), key)
            try:
                return work(db)
            finally:
                db.close()

        def open(self):
            """The rest of the start; the messages the chat ends up with."""
            def run(db):
                window = SimpleNamespace(db=db, key=key, account_id=self.account_id)
                ordered_db_writes.start_server_event_writes(window)
                assert window._server_event_writes.wait_for_pending(10)
                assert window._server_event_writes.close(5)
                return sorted(m["key"]["id"] for m in db.get_messages(JID, limit=50))
            left = self.on_database(run)
            assert self.journal().pending() == []
            return left
    return Account()


class _Dialog:
    def __init__(self, *_a, **_kw):
        self._closing = False

    def ShowModal(self):
        """Closed by the end of the work, never before: that would cancel it."""
        for thread in threading.enumerate():
            if thread.name == "local-history-import":
                thread.join(30)
        return 0

    def __getattr__(self, _name):
        return lambda *_a, **_kw: False


def _import_backup(account, tmp_path, succeeds=True):
    if not (tmp_path / "ios_export").exists():
        _make_ios_fixture(tmp_path)
    source = str(tmp_path / "ios_export")
    request_pending_import(account.folder, account.key,
                           ImportRequest(source_kind=SOURCE_IOS_FOLDER, source_path=source))
    account._run_local_history_import_at_startup()
    assert os.path.isfile(os.path.join(account.folder, LAST_IMPORT_FILE)) is succeeds


CHANGES = {"deleted chat": lambda ids: op_delete_chat(JID, ids=ids),
           "cleared chat": lambda ids: op_clear(JID, int(time.time()), ids, []),
           "deleted messages": lambda ids: op_delete_messages([JID], ids)}


def _no_writes(patch):
    """The journal's file can be read, not written (an antivirus, a full disk)."""
    def refuse(_self, _data, mode="ab"):
        raise PermissionError("locked")
    patch.setattr(Journal, "_write", refuse)


# ── An import ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("change", CHANGES)
def test_an_import_after_the_delete_keeps_everything_it_brought(account, tmp_path, change):
    """Also a message the delete names, which the backup has too."""
    account.fill("EXISTING-ID", "held")
    account.journal().append(CHANGES[change](["EXISTING-ID", "held"]))
    _import_backup(account, tmp_path)
    assert account.journal().settled()
    assert account.open() == IMPORTED


def test_the_delete_is_still_done_in_full(account, tmp_path):
    """The old messages the window did not hold, which only its date covers."""
    account.fill("held", "not-held")
    account.journal().append(op_delete_chat(JID, ids=["held"]))
    _import_backup(account, tmp_path)
    assert account.open() == IMPORTED


@pytest.mark.parametrize("trouble", ["the mark is not written", "the delete fails", "the journal is not read"])
def test_nothing_is_imported_while_a_delete_is_left(account, tmp_path, monkeypatch, trouble):
    account.fill("EXISTING-ID")
    account.journal().append(op_delete_chat(JID, ids=["EXISTING-ID"]))

    def fail(*_a):
        raise OSError("locked")
    with monkeypatch.context() as patch:
        if trouble == "the mark is not written":
            _no_writes(patch)
        elif trouble == "the delete fails":
            patch.setattr(leftover_deletes, "apply_op", fail)
        else:
            patch.setattr("builtins.open", _refusing("server_event_journal.bin"))
        _import_backup(account, tmp_path, succeeds=False)
    assert "local_import_err_generic" in account.spoken
    _import_backup(account, tmp_path)                       # asked for again
    assert account.open() == IMPORTED


def _refusing(name):
    import builtins
    real = builtins.open

    def refuse(path, *args, **kwargs):
        if str(path).endswith(name):
            raise PermissionError("locked")
        return real(path, *args, **kwargs)
    return refuse


@pytest.mark.parametrize("change", CHANGES)
def test_what_an_older_version_left_is_not_run(account, tmp_path, monkeypatch, change):
    """The alphas left it start after start: here the chat came back, was deleted
    again, and then imported."""
    from core import server_event_journal
    account.fill("EXISTING-ID", "held")
    with monkeypatch.context() as patch:
        patch.setattr(server_event_journal, "FORMAT", None)
        account.journal().append(CHANGES[change](["EXISTING-ID", "held"]))
        account.on_database(lambda db: db.delete_messages(JID, ["EXISTING-ID", "held"]))
        patch.setattr(local_history_import_ui, "finish_leftovers_before_adding_history", lambda _mw: True)
        _import_backup(account, tmp_path)
    assert account.open() == IMPORTED
    account.journal().append(op_delete_message([JID], "NEW-VOICE"))
    assert account.open() == ["BLOCKED-PIC", "EXISTING-ID"]
    assert os.path.getsize(os.path.join(account.folder, "server_event_journal.bin")) == 0


def test_a_delete_made_after_the_import_takes_the_imported_too(account, tmp_path):
    account.fill("before")
    _import_backup(account, tmp_path)
    account.journal().append(op_delete_chat(JID))           # in the same second, whatever the clock
    assert account.open() == []


@pytest.mark.parametrize("by_manifest", [True, False])
def test_undoing_the_import_brings_nothing_deleted_back(account, tmp_path, by_manifest):
    account.fill("held", "not-held")
    account.journal().append(op_delete_chat(JID, ids=["held"]))
    _import_backup(account, tmp_path)
    backup, = list_safety_backups(account.folder)
    if not by_manifest:
        os.remove(backup.path + ".imported.json")
    undo_import_from_backup(account.folder, backup.filename)
    assert account.open() == []


# ── A merge ──────────────────────────────────────────────────────────────────

@pytest.fixture
def copy(account, tmp_path):
    """Another copy of the account, made when both had the same: the chat that
    is about to be deleted has the newest messages."""
    other = tmp_path / "copy"
    other.mkdir()
    account.on_database(lambda db: db.insert_message(OTHER, _record("other", OLD - 500, OTHER)))
    account.on_database(lambda db: db.insert_message(JID, _record("not-held", OLD - 100)))
    account.fill("held")
    for folder in (account.folder, str(other)):
        with open(os.path.join(folder, "secret.key"), "wb") as stream:
            stream.write(account.key)
    source = sqlite3.connect(os.path.join(account.folder, "messages.db"))
    target = sqlite3.connect(other / "messages.db")
    source.backup(target)
    source.close()
    target.close()
    return other


def _receives(copy, account, mid, when):
    db = DatabaseBridge(str(copy / "messages.db"), account.key)
    db.insert_message(JID, _record(mid, when))
    db.close()


def test_a_merge_after_the_delete_brings_only_what_is_new(account, copy):
    _receives(copy, account, "new-in-copy", OLD + 100)
    account.journal().append(op_delete_chat(JID, ids=["held"]))
    account._run_account_merge(account.folder, str(copy))
    assert account._account_merged_this_start
    assert account.open() == ["new-in-copy"]


def _delete_normally(account):
    account.on_database(lambda db: db.delete_chat_through(JID, int(time.time()), ["held"]))


def test_what_was_deleted_after_the_copy_was_made_does_not_come_back(account, copy):
    """No journal involved: the delete reached the database long ago."""
    account_merge.remember_origin(account.folder, str(copy))
    _delete_normally(account)
    _receives(copy, account, "new-in-copy", OLD + 100)
    assert account_merge.count_missing(str(copy), account.folder) == 1
    account._run_account_merge(account.folder, str(copy))
    assert account.open() == ["new-in-copy"]


def test_nor_into_the_copy_the_other_was_made_from(account, copy):
    account_merge.remember_origin(str(copy), account.folder)
    _delete_normally(account)
    _receives(copy, account, "new-in-copy", OLD + 100)
    account._run_account_merge(account.folder, str(copy))
    assert account.open() == ["new-in-copy"]


def test_nor_with_the_second_merge(account, copy):
    _receives(copy, account, "new-in-copy", OLD + 100)
    account._run_account_merge(account.folder, str(copy))
    account.on_database(lambda db: db.delete_chat_through(JID, int(time.time()), []))
    _receives(copy, account, "newer-in-copy", OLD + 200)
    account._run_account_merge(account.folder, str(copy))
    assert account.open() == ["newer-in-copy"]


def test_a_merge_into_the_other_side_still_takes_what_that_side_lacks(account, copy):
    """What this side got from a merge says nothing of what the other has."""
    _receives(copy, account, "new-in-copy", OLD + 100)
    account.on_database(lambda db: db.insert_message(JID, _record("only-here", OLD + 150)))
    account._run_account_merge(account.folder, str(copy))
    account_merge.merge_account_data(account.folder, str(copy))
    with sqlite3.connect(copy / "messages.db") as other:
        found = {row[0] for row in other.execute("SELECT message_id FROM messages")}
    other.close()
    assert "only-here" in found


def test_a_message_from_the_future_does_not_hide_the_next_ones(account, copy):
    _receives(copy, account, "wrong-clock", 4_000_000_000)
    account._run_account_merge(account.folder, str(copy))
    account.on_database(lambda db: db.delete_message(JID, "wrong-clock"))
    _receives(copy, account, "next", int(time.time()) + 5)
    account_merge.merge_account_data(str(copy), account.folder)
    assert "next" in account.open()


def test_nothing_is_merged_while_a_delete_is_left(account, copy, monkeypatch):
    _receives(copy, account, "new-in-copy", OLD + 100)
    account.journal().append(op_delete_chat(JID, ids=["held"]))
    with monkeypatch.context() as patch:
        _no_writes(patch)
        account._run_account_merge(account.folder, str(copy))
    assert not hasattr(account, "_account_merged_this_start")
    assert not [name for name in os.listdir(account.folder) if name.startswith(account_merge.BACKUP_PREFIX)]
    assert account.open() == []


# ── The step itself ──────────────────────────────────────────────────────────

def test_an_empty_journal_never_opens_the_database(account, monkeypatch):
    from core import database_bridge
    monkeypatch.setattr(database_bridge, "DatabaseBridge",
                        lambda *_a: pytest.fail("the database was opened for nothing"))
    finish = ordered_db_writes.finish_leftovers_before_adding_history
    assert finish(account)
    account.journal().append(op_delete_message([JID], "a"))      # and no database file
    assert finish(account)
    assert account.journal().settled()
    assert not os.path.exists(os.path.join(account.folder, "messages.db"))


# ── What a copy remembers of the history it shared (core/shared_history.py) ──

def _held(folder):
    conn = sqlite3.connect(os.path.join(str(folder), "messages.db"))
    try:
        return sorted(row[0] for row in conn.execute("SELECT message_id FROM messages"))
    finally:
        conn.close()


def _merge(source, own):
    return account_merge.merge_account_data(str(source), str(own))["messages"]


def test_a_refused_merge_does_not_bring_the_deleted_back_the_next_time(account, copy, monkeypatch):
    _receives(copy, account, "new-in-copy", OLD + 100)
    account.journal().append(op_delete_chat(JID, ids=["held"]))
    with monkeypatch.context() as patch:
        _no_writes(patch)
        account._run_account_merge(account.folder, str(copy))
    account.open()                                          # the delete is finished here
    account._run_account_merge(account.folder, str(copy))
    assert account.open() == ["new-in-copy"]


def test_a_database_put_back_forgets_the_merge_it_never_had(account, copy):
    _receives(copy, account, "new-in-copy", OLD + 100)
    _merge(copy, account.folder)
    safety, = [name for name in os.listdir(account.folder) if name.startswith(account_merge.BACKUP_PREFIX)]
    os.replace(os.path.join(account.folder, safety), os.path.join(account.folder, "messages.db"))
    assert _merge(copy, account.folder) == 1


def test_a_different_copy_in_the_same_folder_brings_what_it_has(account, copy, tmp_path):
    """Two USB sticks, one drive letter."""
    second = tmp_path / "second"
    shutil.copytree(copy, second)
    _receives(copy, account, "one", OLD + 300)
    _receives(second, account, "two", OLD + 200)
    _merge(copy, account.folder)
    shutil.rmtree(copy)
    os.replace(second, copy)
    assert _merge(copy, account.folder) == 1
    assert "two" in _held(account.folder)


def _start_empty(folder, key):
    for name in os.listdir(folder):
        if name.startswith("messages.db"):
            os.remove(os.path.join(folder, name))
    DatabaseBridge(os.path.join(folder, "messages.db"), key).close()


def test_a_lost_database_takes_everything_the_other_has(account, copy):
    account_merge.remember_origin(str(copy), account.folder)
    _start_empty(str(copy), account.key)
    assert _merge(account.folder, copy) == 3


def test_so_does_the_one_the_other_was_made_from(account, copy):
    account_merge.remember_origin(str(copy), account.folder)
    _start_empty(account.folder, account.key)
    assert _merge(copy, account.folder) == 3


def test_a_resync_that_empties_the_chats_forgets_what_was_shared(account, copy):
    _merge(copy, account.folder)
    account_merge.remember_origin(str(copy), account.folder)
    account.on_database(lambda db: (
        db.set_metadata_json("cleared_chats", {"x": 1}),
        db.save_full_state({"chats": {}}, clear_metadata=False)))
    assert account.on_database(lambda db: db.get_metadata_json("cleared_chats")) == {"x": 1}
    assert _merge(copy, account.folder) == 3


def test_the_note_stands_when_the_other_deleted_its_newest(account, copy):
    _receives(copy, account, "newest-there", OLD + 300)
    _merge(copy, account.folder)
    for folder, ids in ((str(copy), ["newest-there"]), (account.folder, ["newest-there", "held"])):
        db = DatabaseBridge(os.path.join(folder, "messages.db"), account.key)
        db.delete_messages(JID, ids)
        db.close()
    assert _merge(copy, account.folder) == 0
    assert "held" not in _held(account.folder)


def test_each_database_has_its_own_id_and_keeps_it(account, tmp_path):
    ids = [account.on_database(lambda db: db.get_metadata(shared_history.ID_KEY)) for _ in range(2)]
    _start_empty(account.folder, account.key)
    ids.append(account.on_database(lambda db: db.get_metadata(shared_history.ID_KEY)))
    assert ids[0] and ids[0] == ids[1] != ids[2]


@pytest.mark.parametrize("value", ["", "x", "[1]", "{}", '[[1, 2]]', '[["a", "b"]]', "null"])
def test_a_damaged_note_is_no_note(account, copy, value):
    _receives(copy, account, "new-in-copy", OLD + 100)
    account.on_database(lambda db: db.set_metadata(shared_history.SHARED_KEY, value))
    db = DatabaseBridge(str(copy / "messages.db"), account.key)
    db.set_metadata(shared_history.COPIED_KEY, value)
    db.close()
    account_merge._write_json(str(copy / account_merge.COPIED_FROM_NAME), {"source": account.folder})
    assert _merge(copy, account.folder) == 1


def test_the_note_is_bounded(account, copy, monkeypatch):
    monkeypatch.setattr(shared_history, "MAX_NOTED", 3)
    for number in range(4):
        _receives(copy, account, f"m{number}", OLD + 100 + number)
        _merge(copy, account.folder)
    noted = account.on_database(lambda db: db.get_metadata_json(shared_history.SHARED_KEY))
    assert len(noted) == 3


def _changes(folder, key, work):
    db = DatabaseBridge(os.path.join(str(folder), "messages.db"), key)
    try:
        return work(db)
    finally:
        db.close()


def test_a_message_that_was_never_here_is_not_noted(account, copy, tmp_path):
    """One the first copy got late, and the merge left out; a third has it too."""
    third = tmp_path / "third"
    shutil.copytree(copy, third)
    _receives(copy, account, "newer", OLD + 300)
    _merge(copy, account.folder)
    _receives(copy, account, "late", OLD + 250)
    _merge(copy, account.folder)
    _receives(third, account, "late", OLD + 250)
    _receives(third, account, "only-there", OLD + 200)
    _merge(third, account.folder)
    assert "only-there" in _held(account.folder)


def test_an_undone_import_is_not_shared_history(account, copy, tmp_path):
    _import_backup(account, tmp_path)
    conn = sqlite3.connect(os.path.join(account.folder, "messages.db"))
    when, newest = conn.execute("SELECT timestamp, message_id FROM messages WHERE message_id IN (?, ?, ?) "
                                "ORDER BY timestamp DESC", IMPORTED).fetchone()
    conn.close()
    _receives(copy, account, newest, when)
    _receives(copy, account, "only-there", when - 5)
    _merge(copy, account.folder)
    backup, = list_safety_backups(account.folder)
    undo_import_from_backup(account.folder, backup.filename)
    _merge(copy, account.folder)
    assert "only-there" in _held(account.folder)


@pytest.mark.parametrize("put_back", ["merge", "import"])
def test_the_portable_gives_back_what_a_safety_copy_put_back_lost(account, copy, tmp_path, put_back):
    if put_back == "merge":
        _merge(copy, account.folder)
    else:
        _import_backup(account, tmp_path)
    account.on_database(lambda db: db.insert_message(JID, _record("later", OLD + 500)))
    portable = tmp_path / "portable"
    shutil.copytree(account.folder, portable)
    account_merge.remember_origin(str(portable), account.folder)
    if put_back == "merge":
        safety, = [name for name in os.listdir(account.folder) if name.startswith(account_merge.BACKUP_PREFIX)]
        os.replace(os.path.join(account.folder, safety), os.path.join(account.folder, "messages.db"))
    else:
        backup, = list_safety_backups(account.folder)
        os.remove(backup.path + ".imported.json")
        undo_import_from_backup(account.folder, backup.filename)
    _merge(portable, account.folder)
    assert "later" in _held(account.folder)


@pytest.mark.parametrize("into_portable", [True, False])
def test_a_chat_that_changed_its_address_does_not_come_back(account, copy, into_portable):
    account_merge.remember_origin(str(copy), account.folder)
    own, other = (copy, account.folder) if into_portable else (account.folder, copy)
    _changes(own, account.key, lambda db: db.delete_chat_through(JID, int(time.time()), []))
    _changes(other, account.key, lambda db: db.merge_or_rename_chat(JID, "5511977777777@s.whatsapp.net"))
    assert _merge(other, own) == 0


def test_the_portable_knows_when_it_was_made_though_the_noted_are_gone(account, copy, monkeypatch):
    monkeypatch.setattr(shared_history, "NEWEST", 1)
    account_merge.remember_origin(str(copy), account.folder)
    _changes(copy, account.key, lambda db: db.delete_chat_through(JID, int(time.time()), []))
    account.on_database(lambda db: db.delete_messages(JID, ["held"]))       # the one noted
    assert _merge(account.folder, copy) == 0


@pytest.mark.parametrize("keeps_metadata", [True, False])
def test_emptying_the_chats_gives_a_new_id_at_once(account, keeps_metadata):
    def run(db):
        old = db.get_metadata(shared_history.ID_KEY)
        db.save_full_state({"chats": {}}, clear_metadata=not keeps_metadata)
        return old, db.get_metadata(shared_history.ID_KEY)
    old, new = account.on_database(run)
    assert old and new and old != new


def test_a_locked_database_still_opens(account):
    account.fill("held")
    other = sqlite3.connect(os.path.join(account.folder, "messages.db"), isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        assert account.on_database(lambda db: [m["key"]["id"] for m in db.get_messages(JID, limit=5)]) == ["held"]
    finally:
        other.execute("ROLLBACK")
        other.close()


def test_so_does_one_that_cannot_be_given_an_id(account, monkeypatch):
    account.fill("held")
    with sqlite3.connect(os.path.join(account.folder, "messages.db")) as conn:
        conn.execute("DELETE FROM system_metadata")
    conn.close()
    monkeypatch.setattr(shared_history, "PUT_SQL", "INSERT INTO no_such_table VALUES (?, ?)")
    assert account.on_database(lambda db: [m["key"]["id"] for m in db.get_messages(JID, limit=5)]) == ["held"]
