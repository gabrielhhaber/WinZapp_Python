"""A message deleted while a page of messages is on its way from the server does
not come back with it, to the screen or to the database (core/message_insert.py)."""

import pytest

import main as main_module
from core.ordered_db_writes import OrderedDbWrites
from core.server_event_journal import op_clear, op_delete_message
from main import MainWindow
from tests.test_absent_chat_sync_outcomes import _AbsentStub, _Resp
from tests.test_deep_history_backfill import _fetch_stub, _msg

CHAT = "chat@g.us"
LID = "133041125077153@lid"


class _Db:
    """What the ordered writer needs, recorded."""

    def __init__(self):
        self.deleted = []

    def delete_message(self, jid, mid):
        self.deleted.append((jid, mid))

    def delete_messages(self, jid, ids):
        self.deleted.extend((jid, mid) for mid in ids)

    def delete_chat_messages_through(self, *args):
        pass


@pytest.fixture
def writer():
    db = _Db()
    writer = OrderedDbWrites(get_db=lambda: db)
    writer.db = db
    yield writer
    writer.close(5)


def _answer_after(monkeypatch, change, response):
    """The deletion lands between the question and the answer."""
    def get(*args, **kwargs):
        change()
        return _Resp(200, {"response": response})
    monkeypatch.setattr(main_module.requests, "get", get)


def _ids(records):
    return [r["key"]["id"] for r in records]


@pytest.mark.parametrize("change, left", [
    (op_delete_message([CHAT], _msg(1)["key"]["id"]), 1),
    (op_delete_message(["other@g.us"], _msg(1)["key"]["id"]), 2),
])
@pytest.mark.parametrize("store_only", [True, False])
def test_an_older_page(monkeypatch, writer, change, left, store_only):
    page = [_msg(1), _msg(2)]
    stub = _fetch_stub(monkeypatch, page)
    stub._server_event_writes = writer
    _answer_after(monkeypatch, lambda: writer.submit_op(change), page)
    got = stub.fetch_older_messages(CHAT, _msg(5), store_only=store_only)
    assert len(got) == left and stub.batched == [(CHAT, left)]


def test_a_page_deleted_whole_does_not_say_the_history_ended(monkeypatch, writer):
    page = [_msg(1)]
    stub = _fetch_stub(monkeypatch, page)
    stub._server_event_writes = writer
    _answer_after(monkeypatch, lambda: writer.submit_op(op_clear(CHAT, 10 ** 12, [], [])), page)
    assert stub.fetch_older_messages(CHAT, _msg(5)) is None and stub.batched == []


def _sync_stub(writer):
    def message(mid, ts):
        return {"key": {"remoteJid": LID, "id": mid, "fromMe": False}, "messageTimestamp": ts,
                "message": {"conversation": mid}, "messageType": "conversation"}
    stub = _AbsentStub(normalized=[message("GONE", 150), message("KEPT", 160)])
    stub._server_event_writes = writer
    return stub


def test_a_sync_page(monkeypatch, writer):
    stub = _sync_stub(writer)
    _answer_after(monkeypatch, lambda: writer.submit_op(op_delete_message([LID], "GONE")), [{"id": "x"}])
    chat = {"remoteJid": LID, "t": 100}
    assert MainWindow.sync_chat_messages(stub, chat) is True
    assert _ids(chat["messages"]["messages"]["records"]) == ["KEPT"]
    assert [_ids(rows) for _, rows in stub.db.inserted] == [["KEPT"]]


def test_a_delete_made_while_the_page_is_being_written_is_repeated(monkeypatch, writer):
    stub = _sync_stub(writer)
    _answer_after(monkeypatch, lambda: None, [{"id": "x"}])
    insert = stub.db.insert_messages_batch

    def delete_then_insert(jid, rows):
        writer.submit_op(op_delete_message([LID], "GONE"))
        assert writer.wait_for_pending(5)
        insert(jid, rows)
    stub.db.insert_messages_batch = delete_then_insert
    assert MainWindow.sync_chat_messages(stub, {"remoteJid": LID, "t": 100}) is True
    assert writer.wait_for_pending(5)
    assert writer.db.deleted == [(LID, "GONE")] * 2
