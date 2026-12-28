"""History brought back by an import or a merge survives a delete that an
earlier run left in the journal, and what was deleted stays deleted
(core/leftover_deletes.py). Real journal, real database, the real importer and
the real merge."""
import os
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from core import account_merge, leftover_deletes, ordered_db_writes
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
