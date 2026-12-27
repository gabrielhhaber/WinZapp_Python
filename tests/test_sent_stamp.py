"""A message sent on Neonize takes the server's time (no echo corrects the PC clock)."""

from concurrent.futures import Future

from core.sent_stamp import apply_server_stamp
from main_window.sent_stamp import SentStampMixin


def _rec(mid, ts, from_me):
    return {"key": {"id": mid, "fromMe": from_me}, "messageTimestamp": ts}


def test_own_row_with_the_clock_ahead_goes_back_before_the_reply():
    # sent at server time 1000, PC clock 90 s ahead; the reply arrived at 1030
    records = [_rec("old", 900, False), _rec("mine", 1090, True), _rec("reply", 1030, False)]
    assert apply_server_stamp(records, "mine", 1000)
    assert [r["key"]["id"] for r in records] == ["old", "mine", "reply"]
    assert records[1]["messageTimestamp"] == 1000


def test_same_stamp_and_unusable_input_change_nothing():
    records = [_rec("mine", 1000, True)]
    assert not apply_server_stamp(records, "mine", 1000)
    for bad in (0, -5, None, True, "1000"):
        assert not apply_server_stamp(records, "mine", bad)
    assert not apply_server_stamp(records, "", 1000)
    assert not apply_server_stamp(records, "ghost", 1000)
    assert not apply_server_stamp(None, "mine", 1000)


def test_a_received_message_is_never_restamped():
    records = [_rec("theirs", 1000, False)]
    assert not apply_server_stamp(records, "theirs", 2000)
    assert records[0]["messageTimestamp"] == 1000


def test_equal_stamps_keep_their_order():
    records = [_rec("a", 1000, False), _rec("mine", 1500, True), _rec("b", 1000, False)]
    apply_server_stamp(records, "mine", 1000)
    assert [r["key"]["id"] for r in records] == ["a", "mine", "b"]


class _Stub:
    _uses_neonize = lambda self: True


def test_fetch_is_skipped_off_neonize_or_without_an_id(monkeypatch):
    started = []
    monkeypatch.setattr("main_window.sent_stamp.threading.Thread",
                        lambda **kw: type("T", (), {"start": lambda self: started.append(kw)})())
    stub = _Stub()
    stub._serialize_msg_id = lambda jid, key: "true_x_y"
    SentStampMixin._fetch_sent_server_stamp(stub, "5511@s.whatsapp.net", None)
    SentStampMixin._fetch_sent_server_stamp(stub, "", "ID")
    stub._uses_neonize = lambda: False
    SentStampMixin._fetch_sent_server_stamp(stub, "5511@s.whatsapp.net", "ID")
    assert started == []
    stub._uses_neonize = lambda: True
    SentStampMixin._fetch_sent_server_stamp(stub, "5511@s.whatsapp.net", "ID")
    assert len(started) == 1


class _Exec:
    def __init__(self):
        self.jobs = []

    def submit(self, fn):
        self.jobs.append(fn)
        f = Future()
        f.set_result(None)
        return f


class _Db:
    def __init__(self):
        self.rows = []

    def insert_message(self, jid, rec):
        self.rows.append((jid, rec["key"]["id"], rec["messageTimestamp"]))


def test_apply_stores_and_refreshes_only_when_the_stamp_changed():
    jid = "5511@s.whatsapp.net"
    records = [_rec("mine", 1090, True), _rec("reply", 1030, False)]
    stub = _Stub()
    stub.chats = {jid: {"messages": {"messages": {"records": records}}}}
    stub.db = _Db()
    stub._msg_bg_executor = _Exec()
    refreshed, listed = [], []
    stub.conversations_panel = type("P", (), {
        "conversation": {"remoteJid": jid},
        "refresh_messages_if_changed": lambda self: refreshed.append(1)})()
    stub._schedule_set_chats = lambda: listed.append(1)
    SentStampMixin._apply_sent_server_stamp(stub, jid, "mine", 1000)
    for job in stub._msg_bg_executor.jobs:
        job()
    assert [r["key"]["id"] for r in records] == ["mine", "reply"]
    assert stub.db.rows == [(jid, "mine", 1000)] and refreshed == [1] and listed == [1]
    SentStampMixin._apply_sent_server_stamp(stub, jid, "mine", 1000)
    assert refreshed == [1] and listed == [1]


def test_apply_finds_the_chat_under_its_other_address():
    phone, lid = "5511@s.whatsapp.net", "99@lid"
    records = [_rec("mine", 1090, True), _rec("reply", 1030, False)]
    stub = _Stub()
    stub.chats = {lid: {"messages": {"messages": {"records": records}}}}
    stub._normalize_jid = lambda j: j
    stub._phone_to_lid = {phone: lid}
    stub.db = _Db()
    stub._msg_bg_executor = _Exec()
    stub._schedule_set_chats = lambda: None
    SentStampMixin._apply_sent_server_stamp(stub, phone, "mine", 1000)
    assert records[0]["messageTimestamp"] == 1000
    for job in stub._msg_bg_executor.jobs:
        job()
    assert stub.db.rows == [(lid, "mine", 1000)]
