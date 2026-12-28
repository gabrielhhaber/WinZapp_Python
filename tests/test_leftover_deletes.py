"""History brought back by an import or a merge survives a delete that an
earlier run left in the journal (core/leftover_deletes.py). Real journal, real
database, the real importer and the real merge."""
import json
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
    LAST_IMPORT_FILE, SOURCE_IOS_FOLDER, ImportRequest, request_pending_import)
from core.server_event_journal import (
    Journal, op_clear, op_delete_chat, op_delete_message, op_delete_messages)
from main_window import account_merge_ui, local_history_import_ui
from tests.test_local_history_import_engine import _make_ios_fixture

JID = "5511988887777@s.whatsapp.net"        # the chat of the iOS fixture
OLD = 1_600_000_000
#: What the fixture's backup has of that chat.
IMPORTED = ["BLOCKED-PIC", "EXISTING-ID", "NEW-VOICE"]


def _record(mid, when=OLD):
    return {"key": {"id": mid, "remoteJid": JID, "fromMe": False}, "messageTimestamp": when,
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
        speak_output = SimpleNamespace(output=lambda _text: None)

        def __init__(self):
            self.folder, self.key = str(folder), key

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


def _import_backup(account, tmp_path):
    source = _make_ios_fixture(tmp_path)
    request_pending_import(account.folder, account.key,
                           ImportRequest(source_kind=SOURCE_IOS_FOLDER, source_path=source))
    account._run_local_history_import_at_startup()
    assert os.path.isfile(os.path.join(account.folder, LAST_IMPORT_FILE)), "nothing was imported"


CHANGES = {"deleted chat": lambda: op_delete_chat(JID, ids=["held"]),
           "cleared chat": lambda: op_clear(JID, int(time.time()), ["held"], ["starred"])}


@pytest.mark.parametrize("change", CHANGES)
def test_an_import_after_the_delete_keeps_everything_it_brought(account, tmp_path, change):
    """And the delete is still done: also the old messages the window did not
    hold, which only its date covers."""
    account.fill("held", "not-held")
    account.journal().append(CHANGES[change]())
    _import_backup(account, tmp_path)
    assert account.journal().pending() == []
    assert account.open() == IMPORTED


@pytest.mark.parametrize("change", CHANGES)
def test_a_delete_an_older_version_never_ran_spares_what_was_imported_since(
        account, tmp_path, monkeypatch, change):
    """The alphas since 3.1.0.6322 left it in the journal, start after start."""
    account.fill("held")
    account.journal().append(CHANGES[change]())
    monkeypatch.setattr(local_history_import_ui, "finish_leftovers_before_adding_history", lambda _mw: None)
    _import_backup(account, tmp_path)
    assert account.open() == IMPORTED


def test_a_delete_made_after_the_import_takes_the_imported_too(account, tmp_path):
    account.fill("before")
    _import_backup(account, tmp_path)
    later = os.path.join(account.folder, LAST_IMPORT_FILE)
    with open(later, encoding="utf-8") as stream:
        summary = json.load(stream)
    with open(later, "w", encoding="utf-8") as stream:
        json.dump({**summary, "timestamp": summary["timestamp"] - 60}, stream)
    account.journal().append(op_delete_chat(JID))
    assert account.open() == []


@pytest.mark.parametrize("op", [op_delete_message([JID], "gone"), op_delete_messages([JID], ["gone"])])
def test_a_message_deleted_by_id_goes_whatever_was_imported_since(account, tmp_path, monkeypatch, op):
    account.fill("gone", "kept")
    account.journal().append(op)
    monkeypatch.setattr(local_history_import_ui, "finish_leftovers_before_adding_history", lambda _mw: None)
    _import_backup(account, tmp_path)
    assert account.open() == sorted([*IMPORTED, "kept"])


@pytest.mark.parametrize("finished_first", [True, False])
def test_a_merged_copy_keeps_what_it_brought(account, tmp_path, monkeypatch, finished_first):
    account.fill("held", "not-held")
    copy = tmp_path / "copy"
    copy.mkdir()
    with open(os.path.join(account.folder, "secret.key"), "wb") as stream:
        stream.write(account.key)
    (copy / "secret.key").write_bytes(account.key)
    with sqlite3.connect(os.path.join(account.folder, "messages.db")) as source, \
            sqlite3.connect(copy / "messages.db") as target:
        source.backup(target)
    source.close()
    target.close()
    db = DatabaseBridge(str(copy / "messages.db"), account.key)
    db.insert_message(JID, _record("from-the-copy", OLD + 100))
    db.close()
    account.journal().append(op_delete_chat(JID, ids=["held"]))
    if not finished_first:
        monkeypatch.setattr(account_merge_ui, "finish_leftovers_before_adding_history", lambda _mw: None)
    account._run_account_merge(account.folder, str(copy))
    assert account._account_merged_this_start
    left = account.open()
    assert "from-the-copy" in left
    assert finished_first or "held" not in left


def test_a_failure_neither_stops_the_import_nor_loses_the_delete(account, monkeypatch):
    account.fill("gone", "kept")
    account.journal().append(op_delete_message([JID], "gone"))

    def fail(*_a):
        raise OSError("locked")
    with monkeypatch.context() as patched:
        patched.setattr(leftover_deletes, "apply_op", fail)
        ordered_db_writes.finish_leftovers_before_adding_history(account)
    assert len(account.journal().pending()) == 1
    assert account.open() == ["kept"]


def test_an_empty_journal_never_opens_the_database(account, monkeypatch):
    from core import database_bridge
    monkeypatch.setattr(database_bridge, "DatabaseBridge",
                        lambda *_a: pytest.fail("the database was opened for nothing"))
    ordered_db_writes.finish_leftovers_before_adding_history(account)
    account.journal().append(op_delete_message([JID], "a"))      # and no database file
    ordered_db_writes.finish_leftovers_before_adding_history(account)
    assert not os.path.exists(os.path.join(account.folder, "messages.db"))


def test_when_history_was_last_added(tmp_path):
    folder = str(tmp_path)
    added_at = leftover_deletes.history_added_at
    assert added_at(folder) == 0
    (tmp_path / "messages.db.before-merge-1000").touch()
    (tmp_path / "messages.db.before-merge-5000.tmp").touch()
    assert added_at(folder) == 1001 * 10 ** 9
    summary = tmp_path / LAST_IMPORT_FILE
    summary.write_text(json.dumps({"timestamp": 2000}), encoding="utf-8")
    assert added_at(folder) == 2001 * 10 ** 9
    summary.write_text("cut sho", encoding="utf-8")         # its own date, then
    os.utime(summary, (3000, 3000))
    assert added_at(folder) == 3001 * 10 ** 9


def test_an_unknown_date_spares_what_the_change_does_not_name(account, monkeypatch):
    account.fill("held", "not-held")
    account.journal().append(op_delete_chat(JID, ids=["held"]))

    def fail(_folder):
        raise PermissionError("x")
    monkeypatch.setattr(leftover_deletes, "history_added_at", fail)
    assert account.open() == ["not-held"]
