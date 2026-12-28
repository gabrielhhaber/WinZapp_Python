"""A READ receipt on status@broadcast is a status view, not a self-read.

whatsmeow sets MessageSource.IsFromMe for a status receipt because the
STATUS is mine (every row stored under status@broadcast already is, per
status_wpp()'s own fromMe split) — not because the receipt's Sender is
another of my own devices. Before this fix every such receipt fell into
read_on_another_device() and the viewer was lost. Regression coverage for
the normal-chat self-read path lives in test_group_receipts.py; this file
only adds the status@broadcast branch and confirms the normal path still
works alongside it."""
import sys
import time
import types
from types import SimpleNamespace as N

import pytest

import server
import status_viewers
from test_chats_server import _msg  # noqa: F401

ME = "5500000000@s.whatsapp.net"
A = "5511911110001@s.whatsapp.net"
STATUS_ID = "STATUS1"


def jid_n(address):
    user, _, srv = address.partition("@")
    return N(User=user, Server=srv)


class EventRegistry:
    """neonize's `cli.event`: keeps the handler of each event type."""

    def __init__(self):
        self.handlers = {}

    def __call__(self, kind):
        def keep(function):
            self.handlers[kind] = function
            return function
        return keep

    def qr(self, function):
        return function


class FakeEvents(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        kind = type(name, (), {})
        setattr(self, name, kind)
        return kind


class FakeNewClient:
    def __init__(self, *args, **kw):
        self.event = EventRegistry()

    def set_force_activate_delivery_receipts(self, active):
        pass

    def connect(self):
        pass


def _session(tmp_path, monkeypatch):
    import neonize
    import neonize.client
    registry = EventRegistry()
    events = FakeEvents("neonize.events")
    monkeypatch.setitem(sys.modules, "neonize.events", events)
    monkeypatch.setattr(neonize, "events", events, raising=False)

    class Client(FakeNewClient):
        def __init__(self, *args, **kw):
            super().__init__(*args, **kw)
            self.event = registry
    monkeypatch.setattr(neonize.client, "NewClient", Client)
    s = server.Session("account1", str(tmp_path / "account1"), None, None)
    s.emitted = []
    s.emit = lambda event, data: s.emitted.append((event, data))
    s._run(None, s.lifecycle.open())
    import neonize.events as nev
    s.receipt = registry.handlers[nev.ReceiptEv]
    s.me = ME
    s.emitted.clear()
    return s


def _receive(s, chat, sender, mine, mid, kind="READ"):
    kind_number = {"DELIVERED": 1, "READ": 4, "PLAYED": 6}[kind]
    s.receipt(s.client, N(
        Type=kind_number, MessageIDs=[mid], Timestamp=int(time.time()),
        MessageSource=N(Chat=jid_n(chat), Sender=jid_n(sender), IsFromMe=mine)))


def test_a_read_receipt_on_my_own_status_records_a_viewer(tmp_path, monkeypatch):
    s = _session(tmp_path, monkeypatch)
    # My own status, mine=True (IsFromMe True because the status is mine);
    # Sender is the viewer, A.
    _receive(s, "status@broadcast", A, True, STATUS_ID)

    viewers = status_viewers.viewers_of(s.db, STATUS_ID)
    assert [(v["jid"], v["t"] > 0) for v in viewers] == [("5511911110001@c.us", True)]
    # Never routed to the self-read-elsewhere path: no chats-update was emitted.
    assert [ev for ev, _ in s.emitted if ev == "chats-update"] == []
    assert any(ev == "status-viewed" for ev, _ in s.emitted)


def test_a_read_receipt_without_is_from_me_is_a_viewer_too(tmp_path, monkeypatch):
    """A voice status' view arrived with IsFromMe False (bridge.log 2026-12-14)
    and was stored as a plain read: the viewers list stayed empty."""
    s = _session(tmp_path, monkeypatch)
    _receive(s, "status@broadcast", A, False, STATUS_ID)
    assert [v["jid"] for v in status_viewers.viewers_of(s.db, STATUS_ID)] == [
        "5511911110001@c.us"]
    assert any(ev == "status-viewed" for ev, _ in s.emitted)


def test_me_reading_someones_status_is_not_a_viewer(tmp_path, monkeypatch):
    s = _session(tmp_path, monkeypatch)
    _receive(s, "status@broadcast", ME, True, "OTHERS_STATUS")
    assert status_viewers.viewers_of(s.db, "OTHERS_STATUS") == []
    assert [ev for ev, _ in s.emitted] == []


def test_is_own_receipt():
    own = {"5500000000", "99"}
    assert status_viewers.is_own_receipt("5500000000@s.whatsapp.net", own)
    assert status_viewers.is_own_receipt("99@lid", own)
    assert status_viewers.is_own_receipt("", own)
    assert not status_viewers.is_own_receipt("5511911110001@c.us", own)


def test_a_status_view_never_reaches_read_on_another_device(tmp_path, monkeypatch):
    """Same receipt shape (IsFromMe True) a normal self-read uses — only the
    chat tells them apart."""
    s = _session(tmp_path, monkeypatch)
    s.db.chat(A, unread=3)
    s.db.message(A, _msg("M1", int(time.time()), A, from_me=False))

    # A real self-read-elsewhere in a normal chat still works.
    _receive(s, A, ME, True, "M1")
    assert any(ev == "chats-update" for ev, _ in s.emitted)

    s.emitted.clear()
    # A status view does NOT: it is recorded as a viewer instead.
    _receive(s, "status@broadcast", A, True, STATUS_ID)
    assert [ev for ev, _ in s.emitted if ev == "chats-update"] == []
    assert status_viewers.viewers_of(s.db, STATUS_ID) != []


def test_viewers_of_ignores_other_receipt_stages():
    """Pure logic: only stage='viewed' rows come back, not a normal
    delivered/read receipt stored for the same message id."""
    calls = []

    class FakeDb:
        def receipts_of(self, msg_id):
            calls.append(msg_id)
            return [("a@c.us", "delivered", 10), ("b@c.us", "viewed", 20)]

    assert status_viewers.viewers_of(FakeDb(), "S1") == [{"jid": "b@c.us", "t": 20}]
    assert calls == ["S1"]


def test_record_view_skips_an_empty_id_list():
    calls = []

    class FakeDb:
        def receipts(self, *args):
            calls.append(args)

    status_viewers.record_view(FakeDb(), [], "a@c.us", 10)
    assert calls == []
    status_viewers.record_view(FakeDb(), ["S1"], "a@c.us", 10)
    assert calls == [(["S1"], "a@c.us", "viewed", 10)]


def test_author_to_mark_seen():
    assert status_viewers.author_to_mark_seen(None) is None
    assert status_viewers.author_to_mark_seen({"fromMe": True, "author": "a@c.us"}) is None
    status = {"fromMe": False, "isStatus": True}
    assert status_viewers.author_to_mark_seen({**status, "author": "a@c.us"}) == "a@c.us"
    assert status_viewers.author_to_mark_seen({**status, "from": "b@c.us"}) == "b@c.us"
    assert status_viewers.author_to_mark_seen({**status, "author": ""}) is None
    assert status_viewers.author_to_mark_seen({**status, "author": "status@broadcast"}) is None
    # an ordinary message is not a status
    assert status_viewers.author_to_mark_seen({"fromMe": False, "author": "a@c.us"}) is None


def test_mark_status_seen_sends_a_read_receipt_on_status_broadcast():
    calls = []
    stub = N(
        db=N(wpp_message=lambda mid: {"fromMe": False, "isStatus": True, "author": "5511911110001@c.us"}),
        client=N(mark_read=lambda *a, **kw: calls.append((a, kw))),
        status="CONNECTED",
        receipt_for=lambda chat, kind: (chat, kind))
    assert server.Session.mark_status_seen(stub, "ST1") is True
    (ids, kw), = calls
    assert ids == ("ST1",)
    assert kw["receipt"] == ("status@broadcast", "READ")
    assert (kw["chat"].User, kw["chat"].Server) == ("status", "broadcast")
    assert (kw["sender"].User, kw["sender"].Server) == ("5511911110001", "s.whatsapp.net")


def test_mark_status_seen_skips_my_own_and_unknown_statuses():
    calls = []
    for stored in (None, {"fromMe": True, "author": "x@c.us"}):
        stub = N(db=N(wpp_message=lambda mid, stored=stored: stored),
                 client=N(mark_read=lambda *a, **kw: calls.append(a)),
                 status="CONNECTED", receipt_for=lambda *a: None)
        assert server.Session.mark_status_seen(stub, "ST1") is False
    assert calls == []


@pytest.mark.parametrize("poster, deleter, status, expected", [
    ("1@lid", "2@lid", True, True),
    ("1@lid", "1:7@lid", True, False),
    ("1@lid", "1@lid", True, False),
    ("55@c.us", "2@lid", True, False),      # two kinds of address say nothing
    ("551@c.us", "559@c.us", True, False),  # nor two forms of a number
    ("1@lid", "", True, False),
    ("1@lid", "2@lid", False, False),       # a group: its admins may
])
def test_only_who_posted_a_status_deletes_it(poster, deleter, status, expected):
    original = {"isStatus": status, "author": poster}
    assert status_viewers.deleted_by_another(original, {"author": deleter}) is expected
    assert not status_viewers.deleted_by_another(None, {"author": deleter})
