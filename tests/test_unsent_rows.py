"""A send nothing confirmed is not retried by WinZapp, so its row is all the
user has: it is marked even when its chat is not on screen, survives the chat
being opened again, and can be sent again whatever its kind (review of
2026-12-26, #1091)."""

import threading
import time
from types import SimpleNamespace

import main as main_module
import pytest
import wx

import core.message_insert as message_insert
import core.message_queue as message_queue
from cryptography.fernet import Fernet
from core.message_insert import settle_claimed
from core.message_queue import MessageQueue, PendingMessage
from core.message_resend import RESEND_DATA_KEY, resend_request
from core.reply_failure import clear_reply_draft
from core.remote_deletions import comparable_local_ids
from core.unsent_rows import (claim_delivered, delivered_id, drop_oldest, memory_only, page_goes_below,
                              page_with_unsent, row_by_local_id)
from core.utils import decrypt_bytes, encrypt
from tests.god_modules import patch_conversations_global
from main import MainWindow
from tests.test_absent_chat_sync_outcomes import _AbsentStub, _Resp
from tests.test_historical_self_chat_guard import _HistoricalStub
from tests.test_send_refusal import _Window
from main_window.message_rules import trim_resident_records
from tests.test_pinned_messages import JID as PINS_JID, Panel as PinnedPanel, message as pinned_message
from tests.test_reading_position import JID_A, _Db, _OpeningStub
from tests.test_unconfirmed_send_recovery import REMOTE, _ResendStub
from ui.conversations import ConversationsPanel


def _row(local_id="L", ts=100, jid=REMOTE, **state):
    return {"_local_id": local_id, "key": {"id": local_id, "fromMe": True, "remoteJid": jid},
            "messageType": "conversation", "message": {"conversation": "oi"},
            "messageTimestamp": ts, **state}


def _stored(mid, ts):
    return {"key": {"id": mid, "fromMe": False, "remoteJid": JID_A}, "messageType": "conversation",
            "message": {"conversation": mid}, "messageTimestamp": ts}


# ── which rows a page read from the database keeps ───────────────────────────

@pytest.mark.parametrize("row, kept", [
    (_row(_send_unconfirmed=True), True),
    (_row(_send_failed=True), True),
    (_row(_local_pending=True), False),        # carried by its own path
    ({**_row(_send_failed=True), "key": {"id": "3EB0", "fromMe": True}}, False),  # stored
    (_stored("x", 100), False),
])
def test_only_what_no_database_has_is_kept(row, kept):
    page = [_stored("a", 50)]
    assert page_with_unsent([row], page) == page + ([row] if kept else [])


def test_a_row_the_page_holds_is_not_doubled():
    row = _row(_send_failed=True)
    (kept,) = page_with_unsent([row], [dict(row)])
    assert kept is row


def test_a_stored_sending_copy_gives_way_to_the_row_that_knows_how_it_ended():
    """Older versions stored it at a sync, under its local id."""
    row = _row(_send_unconfirmed=True, _local_pending=False)
    (kept,) = page_with_unsent([row], [_row(_local_pending=True)])
    assert kept is row
    delivered = {**row, "key": {"id": "3EB0", "fromMe": True}}
    real = {**_stored("3EB0", 100)}
    assert page_with_unsent([delivered], [_row(_local_pending=True), real]) == [real]
    assert page_with_unsent([delivered], [_row(_local_pending=True)]) == [delivered]


def test_opening_the_chat_again_keeps_the_unconfirmed_row():
    stored = [_stored(str(i), i) for i in range(1, 4)]
    panel = _OpeningStub(stored, focused=0)
    panel.main_window.db = _Db(stored)
    lost = _row("L", 50, JID_A, _send_unconfirmed=True)
    conversation = {"remoteJid": JID_A, "messages": {"messages": {"records": stored + [lost]}}}
    for _ in range(2):
        panel._load_conversation_page_from_db(conversation)
        records = conversation["messages"]["messages"]["records"]
        assert [r["key"]["id"] for r in records] == ["1", "2", "3", "L"]
    assert records[-1] is lost


def test_a_page_of_newer_messages_does_not_lose_it():
    """A busy group: more messages than a page came after it. It stays, and the
    messages in between go below it once they are loaded."""
    lost = _row("L", 5, PINS_JID, _send_unconfirmed=True)
    page = [pinned_message(str(i), False, i) for i in (12, 13)]
    panel = PinnedPanel(sorted(page_with_unsent([lost], page), key=lambda m: m["messageTimestamp"]))
    panel.main_window.settings = {"user_interface": {"messages_page_size": 2}}
    panel._is_displayable_message = lambda msg: True
    panel._remember_expanded_window = lambda: None
    asked = []

    def get_messages(_jid, limit, offset):
        asked.append(offset)
        return [pinned_message(str(i), False, i) for i in (11, 10)]
    panel.main_window.db = SimpleNamespace(get_messages=get_messages)
    panel._load_older_messages()
    assert asked == [2]         # the row is not one of the database's
    assert [m["key"]["id"] for m in panel._all_sorted_messages] == ["L", "10", "11", "12", "13"]


def test_only_a_page_newer_than_the_row_goes_below_it():
    rows = [_row("L", 50, _send_failed=True), _stored("a", 60)]
    assert page_goes_below(rows, [_stored("b", 40), _stored("c", 55)])
    assert not page_goes_below(rows, [_stored("b", 40)])
    assert not page_goes_below([_stored("a", 10)], [_stored("b", 40)])


def test_the_cuts_of_a_long_conversation_keep_it():
    row = _row("L", 1, _send_unconfirmed=True)
    records = [row] + [_stored(str(i), i) for i in range(2, 32)]
    drop_oldest(records, 5)
    assert records[0] is row and [r["key"]["id"] for r in records[1:3]] == ["6", "7"]
    trim_resident_records(records, False, 10)
    assert records[0] is row and len(records) == 11 and records[-1]["key"]["id"] == "31"


# ── never in the database ────────────────────────────────────────────────────

@pytest.mark.parametrize("row, stays_out", [
    (_row(_local_pending=True), True), (_row(_send_unconfirmed=True), True),
    (_row(_send_failed=True), True), (_row(_send_failed=True, _reply_quote_missing=True), False),
    ({**_row(), "key": {"id": "3EB0"}}, False), (_stored("x", 1), False),
])
def test_what_whatsapp_has_not_taken_is_not_written(row, stays_out):
    assert memory_only(row) is stays_out


@pytest.mark.asyncio
async def test_neither_a_sync_nor_the_full_save_stores_it(in_memory_db):
    rows = [_row("P", _local_pending=True), _row("U", _send_unconfirmed=True), _stored("m1", 5)]
    await in_memory_db.insert_messages_batch(JID_A, rows)
    assert [m["key"]["id"] for m in await in_memory_db.get_messages(JID_A)] == ["m1"]
    chat = {"remoteJid": JID_A, "messages": {"messages": {"records": rows + [_stored("m2", 6)]}}}
    await in_memory_db.import_from_dict({"chats": {JID_A: chat}})
    assert {m["key"]["id"] for m in await in_memory_db.get_messages(JID_A)} == {"m1", "m2"}


@pytest.mark.asyncio
@pytest.mark.parametrize("echo_first", [True, False])
async def test_a_late_echo_takes_away_a_copy_already_stored(in_memory_db, echo_first):
    from core.message_insert import forget_local_id
    left = {**_row("L"), "_local_id": "other"}      # as an old version wrote it
    await in_memory_db.insert_message(JID_A, left)
    jobs, calls, gone = [], [], []
    window = SimpleNamespace(
        _phone_to_lid={JID_A: "1@lid"},
        _msg_bg_executor=SimpleNamespace(submit=jobs.append),
        db=SimpleNamespace(update_message_id=lambda *a: calls.append(a),
                           delete_message=lambda *a: gone.append(a)))
    forget_local_id(window, JID_A, "L", "3EB0")
    jobs[0]()
    assert calls == [(JID_A, "L", "3EB0")] and gone == [("1@lid", "L")]
    echo = {**_stored("3EB0", 100)}
    if echo_first:
        await in_memory_db.insert_message(JID_A, echo)
    for call in calls:
        await in_memory_db.update_message_id(*call)
    if not echo_first:
        await in_memory_db.insert_message(JID_A, echo)
    assert [m["key"]["id"] for m in await in_memory_db.get_messages(JID_A)] == ["3EB0"]


# ── delivered, and a sync says so before the echo ────────────────────────────

def _server(mid, ts=101, text="oi", mine=True):
    return {"key": {"id": mid, "fromMe": mine, "remoteJid": REMOTE}, "messageType": "conversation",
            "message": {"conversation": text}, "messageTimestamp": ts}


@pytest.mark.parametrize("fetched, known, sent_ids, claimed", [
    ([_server("R")], [], (), {"L"}),
    ([_server("R", text="other")], [], (), set()),
    ([_server("R", mine=False)], [], (), set()),
    ([_server("R")], [_server("R")], (), set()),        # it was here already: another message
    ([_server("R")], [], ("R",), set()),                # the answer of another send
    ([_server("R", ts=100 - 3600)], [], (), set()),     # an old "oi"
])
def test_a_new_text_of_ours_claims_the_unconfirmed_row(fetched, known, sent_ids, claimed):
    assert claim_delivered(fetched, known + [_row(_send_unconfirmed=True)], sent_ids) == dict.fromkeys(claimed, "R")


def test_each_message_claims_one_row_and_only_once():
    rows = [_row("A", 100, _send_unconfirmed=True), _row("B", 100, _send_unconfirmed=True)]
    assert claim_delivered([_server("R")], rows) == {"A": "R"}
    assert claim_delivered([_server("R")], rows) == {"A": "R"}
    assert claim_delivered([_server("R"), _server("S")], rows) == {"A": "R", "B": "S"}


def test_a_row_still_being_sent_stays_until_its_answer():
    row = _row(_local_pending=True)
    assert claim_delivered([_server("R")], [row]) == {}
    chats = {REMOTE: {"messages": {"messages": {"records": [row]}}}}
    assert delivered_id(chats, "L") == (REMOTE, "R")


def test_the_sync_leaves_one_copy_of_a_delivered_message(monkeypatch):
    """500, sync, echo: the sync brings the message, and the echo that follows
    finds its id there and has nothing to claim."""
    calls = []
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **k: calls.append((fn, a)))
    stub = _AbsentStub(normalized=[_server("R")])
    stub.chats[REMOTE] = {"remoteJid": REMOTE, "messages": {"messages": {"records": [
        _row("L", _send_unconfirmed=True), _row("F", _send_failed=True)]}}}
    monkeypatch.setattr(main_module.requests, "get", lambda *a, **k: _Resp(200, {"response": [{"id": "x"}]}))
    assert MainWindow.sync_chat_messages(stub, {"remoteJid": REMOTE, "t": 100}) is True
    records = stub.chats[REMOTE]["messages"]["messages"]["records"]
    assert sorted(r["key"]["id"] for r in records) == ["F", "R"]
    assert (settle_claimed, (stub, REMOTE, {"L": "R"})) in calls


def test_history_that_brings_it_takes_the_rows_place(monkeypatch):
    stub = _HistoricalStub()
    stub.forgotten = []
    monkeypatch.setattr(message_insert, "forget_local_id", lambda window, *a: window.forgotten.append(a))
    stub.chats[REMOTE] = {"remoteJid": REMOTE, "messages": {"messages": {"records": [
        _row("L", _send_unconfirmed=True)]}}}
    stub.on_historical_message(_server("R"))
    records = stub.chats[REMOTE]["messages"]["messages"]["records"]
    assert [r["key"]["id"] for r in records] == ["R"]
    assert stub.forgotten == [(REMOTE, "L", "R")]


def test_a_failed_answer_after_the_sync_is_read_as_delivered():
    row = _row(_local_pending=True)
    copy = {**_server("R"), "status": 3}
    copy["key"]["participant"] = "9@lid"      # what a quote in a group needs
    records = [row, copy]
    claim_delivered([records[1]], [row])
    window = _Window()
    window.chats = {REMOTE: {"messages": {"messages": {"records": records}}}}
    window.sent, window._schedule_refresh_messages = [], lambda: None
    window._on_message_sent = lambda local_id, **kw: window.sent.append((local_id, kw))
    window._on_message_unconfirmed("L")
    assert window.sent == [("L", {"real_id": "R", "remote_jid": REMOTE})]
    assert records == [row] and window.spoken == []
    assert (row["key"]["participant"], row["messageTimestamp"], row["status"]) == ("9@lid", 101, 3)


# ── marking it ───────────────────────────────────────────────────────────────

class _Panel:
    _mark_message_failed = ConversationsPanel._mark_message_failed
    _mark_message_unconfirmed = ConversationsPanel._mark_message_unconfirmed
    _mark_message_not_sent = ConversationsPanel._mark_message_not_sent

    def __init__(self, row, on_screen):
        self.saved = []
        self.main_window = SimpleNamespace(_schedule_save=lambda dirty_jid=None: self.saved.append(dirty_jid))
        self._outgoing_virtual_messages = {row["_local_id"]: row}
        self._sorted_messages = [row] if on_screen else []
        self.messages_list = SimpleNamespace(SetItemText=lambda *a: None, RefreshItem=lambda i: None)
        self._hide_media_transfer_gauge = lambda: None
        self._render_message_line = lambda m: ""


@pytest.mark.parametrize("on_screen", [True, False])
@pytest.mark.parametrize("mark, state", [
    ("_mark_message_failed", "_send_failed"), ("_mark_message_unconfirmed", "_send_unconfirmed")])
def test_the_row_is_marked_on_screen_or_not(mark, state, on_screen):
    row = _row(_local_pending=True)
    panel = _Panel(row, on_screen)
    getattr(panel, mark)("L")
    assert row[state] is True and row["_local_pending"] is False
    assert panel._outgoing_virtual_messages == {} and panel.saved == [REMOTE]


# ── what reads the rows ──────────────────────────────────────────────────────

@pytest.mark.parametrize("state", ["_local_pending", "_send_failed", "_send_unconfirmed"])
def test_a_message_the_phone_never_had_was_not_deleted_there(state):
    old = int(time.time()) - 3600
    records = [_stored("a", old), _row("L", old + 1, **{state: True})]
    assert comparable_local_ids(records, 200, time.time() - 120, None) == {"a"}


def test_a_row_is_found_in_its_own_chat():
    row = _row()
    chats = {"other": {}, REMOTE: {"messages": {"messages": {"records": [_stored("a", 1), row]}}}}
    assert row_by_local_id(chats, "L") == (REMOTE, row)
    assert row_by_local_id(chats, "M") is None and row_by_local_id(chats, "") is None


# ── sending it again ─────────────────────────────────────────────────────────

POLL = {"name": "Q", "options": ["a", "b"], "selectableCount": 1, "durationSeconds": 3600}
CARD = {"remoteJid": "5511888888888@s.whatsapp.net"}


@pytest.fixture
def run_now(monkeypatch):
    """Threads and wx.CallAfter run at once, in order."""
    import wx
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **k: fn(*a, **k))

    class Now:
        def __init__(self, target, args=(), **_kw):
            self.start = lambda: target(*args)
    monkeypatch.setattr(threading, "Thread", Now)


@pytest.mark.parametrize("kind, data, sent_as", [
    ("contactMessage", ("contact", CARD), "contact_info"), ("pollCreationMessage", ("poll", POLL), "poll")])
def test_a_contact_and_a_poll_are_sent_again_as_they_were(run_now, kind, data, sent_as):
    body = {kind: {"name": "Q"}}
    row = _row(_send_unconfirmed=True, **{RESEND_DATA_KEY: data})
    row.update(messageType=kind, message=body)
    panel = _ResendStub([row])
    panel._on_menu_resend_message(row)
    [pending] = panel.main_window.message_queue.enqueued
    assert getattr(pending, sent_as) == data[1] and pending.local_id != "L"
    [new] = panel.registered
    assert (new["messageType"], new["message"]) == (kind, body) and new["_local_pending"] is True
    assert panel.removed_ids == [{"L"}]
    # Failed again, it can be sent again.
    assert resend_request({**new, "_send_failed": True}) == data


class _VoicePanel(_ResendStub):
    _resend_voice_copy = ConversationsPanel._resend_voice_copy
    _nr_begin_action = ConversationsPanel._nr_begin_action
    _nr_attempt_begin = ConversationsPanel._nr_attempt_begin
    _nr_attempt_end = ConversationsPanel._nr_attempt_end
    _nr_attempt_context_alive = ConversationsPanel._nr_attempt_context_alive
    _nr_attempt_may_speak = ConversationsPanel._nr_attempt_may_speak
    _nr_pending_row_alive = ConversationsPanel._nr_pending_row_alive
    _nr_pending_record_alive = ConversationsPanel._nr_pending_record_alive
    _nr_pending_announce = ConversationsPanel._nr_pending_announce
    _record_position = staticmethod(ConversationsPanel._record_position)


@pytest.fixture
def voice(tmp_path, monkeypatch, run_now):
    patch_conversations_global(monkeypatch, "data_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    (tmp_path / "voice_messages").mkdir()
    key = Fernet.generate_key()
    copy = tmp_path / "voice_messages" / "L.msv"
    copy.write_bytes(encrypt(b"OggS-the-voice", key))
    row = _row(_send_unconfirmed=True, _is_voice_recording=True,
               **{RESEND_DATA_KEY: ("voice", str(copy), "audio/mp4")})
    row.update(messageType="audioMessage", message={"audioMessage": {"seconds": 3, "ptt": True}})
    panel = _VoicePanel([row])
    window = panel.main_window
    window.key, window._chat_jids_equivalent = key, lambda a, b: a == b
    window.get_chat = lambda jid: {"messages": {"messages": {"records": [row]}}}
    return panel, row, copy


def test_a_voice_message_is_sent_again_from_its_copy(voice):
    panel, row, copy = voice
    panel._on_menu_resend_message(row)
    [pending] = panel.main_window.message_queue.enqueued
    assert (pending.ogg_bytes, pending.voice_mimetype) == (b"OggS-the-voice", "audio/mp4")
    assert pending.recording_path is None
    [new] = panel.registered
    new_copy = copy.with_name(pending.local_id + ".msv")
    assert new[RESEND_DATA_KEY] == ("voice", str(new_copy), "audio/mp4")
    assert decrypt_bytes(new_copy.read_bytes(), panel.main_window.key) == b"OggS-the-voice"
    assert not copy.exists() and panel.removed_ids == [{"L"}] and panel._nr_attempts == {}
    # The sent sound: nothing but the row plays it, the send has no recording file.
    assert "_is_voice_recording" not in new and new["message"] == row["message"]


def test_a_voice_message_is_not_sent_twice_by_two_presses(voice, monkeypatch):
    panel, row, _copy = voice
    waiting = []
    monkeypatch.setattr(threading, "Thread", lambda target, **_kw: SimpleNamespace(
        start=lambda: waiting.append(target)))
    panel._on_menu_resend_message(row)
    panel._on_menu_resend_message(row)
    assert len(waiting) == 1


def test_another_chat_opened_meanwhile_leaves_the_row_and_its_copy(voice, tmp_path):
    panel, row, copy = voice
    panel.conversation = {"remoteJid": "other@s.whatsapp.net"}
    panel._on_menu_resend_message(row)
    assert panel.main_window.message_queue.enqueued == [] and panel.removed_ids == []
    assert [p.name for p in (tmp_path / "voice_messages").iterdir()] == [copy.name]
    assert panel.main_window.spoken == ["resend_left_chat"]


def test_without_its_copy_a_voice_message_offers_nothing(voice):
    _panel, row, copy = voice
    copy.unlink()
    assert resend_request(row) is None


def test_a_delivered_message_forgets_what_it_would_send_again():
    record = _row(**{RESEND_DATA_KEY: ("contact", CARD)})
    clear_reply_draft(record)
    assert RESEND_DATA_KEY not in record


# ── the recording's plaintext file ───────────────────────────────────────────

@pytest.mark.parametrize("answer, kept", [
    ({"ok": False, "retry": False, "ambiguous": True}, False),
    ({"ok": False, "retry": False}, False),
    ({"ok": False, "retry": False, "disconnected": True}, True),     # still queued
])
def test_a_recording_leaves_no_plaintext_once_its_send_is_over(monkeypatch, tmp_path, answer, kept):
    told = threading.Event()
    monkeypatch.setattr(message_queue.wx, "CallAfter", lambda fn, *a: told.set(), raising=False)
    asked = threading.Event()

    def send(*_args, **_kwargs):
        asked.set()
        return dict(answer)
    window = SimpleNamespace(offline_mode=False, _wa_connected=True, send_audio_message=send,
                             _on_message_unconfirmed=None, _on_message_failed=None)
    wav = tmp_path / "tmp.wav"
    wav.write_bytes(b"RIFF")
    queue = MessageQueue(window)
    try:
        queue.enqueue(PendingMessage("L", REMOTE, audio_path=str(wav), ogg_bytes=b"x"))
        assert asked.wait(5)
        if not kept:
            assert told.wait(5)
        limit = time.time() + 5
        while wav.exists() and not kept and time.time() < limit:
            time.sleep(0.01)
        assert wav.exists() is kept
    finally:
        queue.stop()


def test_encoded_bytes_alone_are_sent_as_a_voice_message(monkeypatch):
    monkeypatch.setattr(message_queue.wx, "CallAfter", lambda fn, *a: None, raising=False)
    sent, given = threading.Event(), {}

    def send(jid, path, quoted=None, ogg_bytes=None, voice_mimetype=""):
        given.update(path=path, ogg=ogg_bytes)
        sent.set()
        return "3EB0"
    queue = MessageQueue(SimpleNamespace(
        offline_mode=False, _wa_connected=True, send_audio_message=send, _on_message_sent=None,
        _own_sent_ids=set(), _own_sent_ids_lock=threading.Lock()))
    try:
        queue.enqueue(PendingMessage("L", REMOTE, ogg_bytes=b"x"))
        assert sent.wait(5) and given == {"path": None, "ogg": b"x"}
    finally:
        queue.stop()
