"""A status its poster deleted leaves the Status tab at once.

Reported: a contact posted a photo and deleted it ten seconds later. The
deletion reached WinZapp, but it carries the id of the status it withdraws, and
_store_status_update() dropped it as a duplicate: the photo stayed listed for
the rest of the 24 hours.
"""

import copy
import threading
from types import SimpleNamespace

import pytest

from core.revoked_record import is_revoked_record
from core.status_revokes import mark_statuses_revoked, revoked_ids, without_withdrawn
from core.transcription import stored
from main_window import chats_store as store_module
from main_window import status_transcription as transcription_module
from main_window.chats_store import ChatsStoreMixin
from main_window.status_transcription import StatusTranscriptionMixin
from status_panel import StatusPanel
from status_tab import status_loading as loading_module
from tests.test_edited_marker_survives_sync import _Normalizer

POSTER = "111@lid"
OTHER = "222@lid"


def _status(msg_id="S1", participant=POSTER, **extra):
    return {"key": {"id": msg_id, "fromMe": False, "remoteJid": "status@broadcast",
                    "participant": participant},
            "messageType": "imageMessage", "message": {"imageMessage": {"caption": "secret"}},
            "messageTimestamp": 1700000000, **extra}


def _wire_revoke(target="S1", participant=POSTER):
    """The deletion as the engine sends it: an id of its own, the target's key."""
    def key(msg_id):
        return {"id": msg_id, "fromMe": False, "remote": "status@broadcast",
                "participant": participant,
                "_serialized": f"false_status@broadcast_{msg_id}_{participant}"}
    return {"id": key("NOTICE"), "type": "revoked", "protocolMessageKey": key(target),
            "from": "status@broadcast", "to": "5500@c.us", "author": participant,
            "fromMe": False, "t": 1700000010, "body": ""}


def _revoke(target="S1", participant=POSTER):
    return _Normalizer()._normalize_wpp_message(_wire_revoke(target, participant))


class _Db:
    """The status_updates table: a row per (participant, id), copied on write."""

    def __init__(self):
        self.rows = {}

    def upsert_status_update(self, participant, msg):
        self.rows[(participant, msg["key"]["id"])] = copy.deepcopy(msg)


class _Panel:
    _parse_statuses = StatusPanel._parse_statuses
    _merge_status_lists = staticmethod(StatusPanel._merge_status_lists)
    _merge_status_contacts = staticmethod(StatusPanel._merge_status_contacts)
    _reconcile_my_status_cache = StatusPanel._reconcile_my_status_cache
    _fetch_statuses_from_api = StatusPanel._fetch_statuses_from_api
    _load_statuses = StatusPanel._load_statuses
    _show_loaded_statuses = StatusPanel._show_loaded_statuses
    _list_is_loading = False

    def __init__(self, window):
        self.main_window = window
        self.shown = None

    def IsShown(self):
        return True

    def _resolve_name(self, jid):
        return jid

    def _set_list_loading(self):
        pass

    def _redraw_unsent_rows(self):
        waiting, self._waiting_statuses = self._waiting_statuses, None
        self._populate_list(*waiting)

    def _populate_list(self, my_statuses, contacts):
        self.shown = [s["key"]["id"] for c in contacts for s in c["statuses"]]


class _Window:
    for _name in ("_store_status_update", "_refresh_shown_status_tab", "revoke_status_updates"):
        locals()[_name] = getattr(ChatsStoreMixin, _name)
    for _name in ("_persist_status_records", "_cached_status_records",
                  "_shown_status_copies", "_status_panel_get", "store_status_transcription",
                  "_maybe_auto_transcribe_status"):
        locals()[_name] = getattr(StatusTranscriptionMixin, _name)
    del _name

    def __init__(self):
        self.settings = {}
        self.i18n = SimpleNamespace(t=lambda key: key)
        self.db = _Db()
        self._status_updates = {}
        self.wpp_server, self.wpp_port, self.token, self.ws = "http://x", 1, "t", None
        self.panel = _Panel(self)
        self.navigation_panel = SimpleNamespace(status_panel=self.panel)

    def _is_self_jid(self, jid):
        return False


@pytest.fixture
def answer():
    """What GET /statuses says; a test changes it."""
    return {"myStatus": [], "myStatusReady": False, "contacts": []}


@pytest.fixture
def window(monkeypatch, answer):
    """Threads and wx.CallAfter run in place: the outcome is on the next line."""

    class _Now:
        def __init__(self, target=None, args=(), kwargs=None, **_):
            self.start = lambda: target(*args, **(kwargs or {}))

    fake_threading = SimpleNamespace(Thread=_Now, Lock=threading.Lock)
    monkeypatch.setattr(store_module, "threading", fake_threading)
    monkeypatch.setattr(transcription_module, "threading", fake_threading)
    call_now = SimpleNamespace(CallAfter=lambda fn, *args: fn(*args))
    monkeypatch.setattr(store_module, "wx", call_now)
    monkeypatch.setattr(loading_module, "wx", call_now)
    monkeypatch.setattr(loading_module, "api_get", lambda *a, **k: SimpleNamespace(
        status_code=200, json=lambda: {"response": answer}))
    return _Window()


def test_the_deletion_arrives_under_the_id_of_the_status():
    revoke = _revoke("S1")
    assert revoke["key"]["id"] == "S1"
    assert is_revoked_record(revoke)


def test_a_deleted_status_leaves_the_tab_the_memory_and_the_database(window):
    window._store_status_update(_status("S1"))
    window._store_status_update(_status("S2"))
    assert sorted(window.panel.shown) == ["S1", "S2"]

    window._store_status_update(_revoke("S1"))

    assert window.panel.shown == ["S2"]
    assert "secret" not in str([r for r in window._status_updates[POSTER]
                                if r["key"]["id"] == "S1"])
    assert is_revoked_record(window.db.rows[(POSTER, "S1")])
    assert "secret" not in str(window.db.rows[(POSTER, "S1")])


def test_only_the_status_named_by_the_deletion_changes(window):
    window._store_status_update(_status("S1"))
    window._store_status_update(_status("S2", OTHER))
    window._store_status_update(_revoke("S1"))
    assert window._status_updates[OTHER] == [_status("S2", OTHER)]


def test_it_is_found_under_the_posters_other_address(window):
    window._store_status_update(_status("S1", "5511@s.whatsapp.net"))
    window._store_status_update(_revoke("S1", POSTER))
    assert window.panel.shown == []
    assert is_revoked_record(window.db.rows[("5511@s.whatsapp.net", "S1")])


def test_the_original_after_its_deletion_does_not_come_back(window):
    window._store_status_update(_revoke("S1"))
    window._store_status_update(_status("S1"))
    window.panel._load_statuses()
    assert window.panel.shown == []
    assert is_revoked_record(window.db.rows[(POSTER, "S1")])


def _server_lists(window, answer, *ids):
    window.ws = SimpleNamespace(_normalize_wpp_message=lambda record: record)
    answer["contacts"] = [{"jid": POSTER, "msgs": [_status(i) for i in ids]}]


@pytest.mark.parametrize("named", [True, False])
def test_an_answer_that_still_carries_the_original_does_not_show_it(window, answer, named):
    """The server's copy can be older than the deletion, and an original that
    was only decrypted later comes after it."""
    window._store_status_update(_status("S1"))
    window._store_status_update(_revoke("S1"))
    _server_lists(window, answer, "S1", "S2")
    answer["revoked"] = ["S1"] if named else []
    window.panel._load_statuses()
    assert window.panel.shown == ["S2"]


def test_a_deletion_missed_and_carried_by_the_same_answer_is_not_listed(window, answer):
    _server_lists(window, answer, "S1", "S2")
    answer["revoked"] = ["S1"]
    window.panel._load_statuses()
    assert window.panel.shown == ["S2"]


def test_a_load_asked_for_before_the_one_shown_is_dropped(window):
    shown = window.panel._show_loaded_statuses
    contact = {"jid": POSTER, "statuses": [_status("S1")]}
    shown(20, [], [], True)
    shown(19, [], [contact], True)
    assert window.panel.shown == []
    window.panel._list_is_loading = True        # nothing else would end "Loading"
    shown(18, [], [contact], False)
    assert window.panel.shown == ["S1"]
    window.panel._list_is_loading = False
    shown(19, [], [], True)
    assert window.panel.shown == ["S1"]


def test_a_load_that_was_under_way_leaves_the_deleted_status_out(window):
    window._store_status_update(_revoke("S1"))
    new, seen = _status("S1"), _status("S2")
    contacts = [{"jid": POSTER, "viewed_all": False, "statuses": [new, seen]},
                {"jid": OTHER, "statuses": [_status("S1", OTHER)]}]
    left = without_withdrawn([new], contacts, {"S1"}, ["S2"])
    assert left == ([], [{"jid": POSTER, "viewed_all": True, "statuses": [seen]}])
    window.panel._show_loaded_statuses(10 ** 9, [], contacts, False)
    assert window.panel.shown == ["S2"]


def test_a_late_write_of_the_original_writes_the_tombstone(window):
    """Each write runs on a thread of its own: the original's can land last."""
    original = _status("S1")
    window._store_status_update(original)
    window._store_status_update(_revoke("S1"))
    window.db.upsert_status_update(POSTER, original)
    assert is_revoked_record(window.db.rows[(POSTER, "S1")])


def test_a_deletion_delivered_twice_writes_and_redraws_once(window):
    window._store_status_update(_status("S1"))
    window._store_status_update(_revoke("S1"))
    window.panel.shown = "not redrawn"
    window._store_status_update(_revoke("S1"))
    assert window.panel.shown == "not redrawn"
    assert len(window._status_updates[POSTER]) == 1


def test_a_deletion_missed_while_closed_is_learned_from_the_server(window, answer):
    window._store_status_update(_status("S1"))
    window._store_status_update(_status("S2"))
    answer["revoked"] = ["S1"]
    window.panel._load_statuses()
    assert window.panel.shown == ["S2"]
    assert is_revoked_record(window.db.rows[(POSTER, "S1")])


def test_a_transcription_that_ends_after_the_deletion_is_not_kept(window):
    status = _status("S1", messageType="audioMessage", message={"audioMessage": {}})
    window._store_status_update(status)
    window._store_status_update(_revoke("S1"))
    answer = window.store_status_transcription(_status("S1"), {"text": "secret"}, existing=True)
    assert answer == stored.SAVE_MISSING
    assert "secret" not in str(window._status_updates)


def test_the_saved_transcription_goes_with_the_status():
    record = _status("S1", **{stored.TRANSCRIPTION_KEY: {"text": "secret"}})
    assert mark_statuses_revoked({POSTER: [record]}, {"S1"}) == [(POSTER, record)]
    assert "secret" not in str(record)


@pytest.mark.parametrize("answer,records,expected", [
    ({"revoked": ["A", "", None, 3]}, [], {"A"}),
    ({}, [_revoke("B"), _status("C")], {"B"}),       # WhatsApp Web's store
    ({"revoked": None}, [None, {}], set()),
    (None, [], set()),
])
def test_the_ids_a_server_answer_says_were_deleted(answer, records, expected):
    assert revoked_ids(answer, records) == expected
