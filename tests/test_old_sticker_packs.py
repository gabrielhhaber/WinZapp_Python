"""Sticker packs stored as text before WinZapp knew the type
(core/old_sticker_packs.py, main_window/old_sticker_packs.py)."""
import asyncio
import base64
import copy
from types import SimpleNamespace

import pytest

import main_window.old_sticker_packs as mixin_module
from core import old_sticker_packs as packs
from core.database import DatabaseManager
from core.notification_manager import _extract_context_info
from core.stickers import sticker_pack_line
from core.utils import is_message_forwarded
from core.websocket_client import WebSocketClient
from main_window.message_events import MessageEventsMixin
from main_window.old_sticker_packs import OldStickerPacksMixin
from ui.conversation_panel.message_rendering import MessageRenderingMixin

JID = "5511999990000@s.whatsapp.net"
LID = "111@lid"
THUMBNAIL = base64.b64encode(b"\xff\xd8\xff\xe0" + bytes(range(256))).decode()
RAW = {"id": f"false_{JID}_P1", "from": JID, "type": "sticker-pack", "body": THUMBNAIL, "t": 5,
       "filename": "Cats", "stickerPackPublisher": "Ana", "stickers": [{"emojis": ["😺"]}]}


def _old(message_id="P1", text=THUMBNAIL):
    return {"key": {"id": message_id, "remoteJid": JID, "fromMe": False},
            "messageType": "conversation", "message": {"conversation": text},
            "messageTimestamp": 5}


def _normalized(raw):
    return WebSocketClient._normalize_wpp_message(
        SimpleNamespace(_clean_jid=lambda jid: jid, main_window=SimpleNamespace()), raw)


@pytest.mark.parametrize("picture", [b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"RIFF"])
def test_a_text_that_is_only_a_picture_is_a_pack(picture):
    old = _old(text=base64.b64encode(picture + bytes(300)).decode())
    found = packs.recognise(old)
    assert found["messageType"] == "stickerPackMessage"
    assert sticker_pack_line(found["message"]["stickerPackMessage"],
                             SimpleNamespace(t=lambda key: key)) == "sticker_pack"


@pytest.mark.parametrize("text", [
    "", None, "/9j/ is how a JPEG starts", "/9j/" + "A" * 50, "see " + THUMBNAIL,
    THUMBNAIL + " what is this?", "A" * 400])
def test_any_other_text_stays_a_text(text):
    old = _old(text=text)
    assert packs.recognise(old) == _old(text=text)


def test_a_reply_keeps_what_it_answers():
    old = {**_old(), "messageType": "extendedTextMessage",
           "message": {"extendedTextMessage": {"text": THUMBNAIL, "contextInfo": {"stanzaId": "Q"}}}}
    packs.recognise(old)
    assert old["message"]["stickerPackMessage"]["contextInfo"] == {"stanzaId": "Q"}
    assert packs.settle(old, "sticker-pack", _normalized(RAW))
    assert old["message"]["stickerPackMessage"]["contextInfo"] == {"stanzaId": "Q"}


def test_the_details_replace_the_bare_pack():
    old = packs.recognise(_old())
    assert packs.waiting([old, _old("T", "hi")]) == [old]
    assert packs.settle(old, "sticker-pack", _normalized(RAW))
    pack = old["message"]["stickerPackMessage"]
    assert (pack["name"], pack["publisher"], len(pack["stickers"])) == ("Cats", "Ana", 1)
    assert packs.waiting([old]) == [] and not packs.settle(old, "sticker-pack", _normalized(RAW))


@pytest.mark.parametrize("raw_type", ["sticker-pack", "chat"])
@pytest.mark.parametrize("now", [
    {"messageType": "protocolMessage", "message": {"protocolMessage": {"type": "REVOKE"}}},
    {"messageType": "conversation", "message": {"conversation": "edited"}}])
def test_an_answer_that_comes_after_a_delete_for_everyone_or_an_edit_is_dropped(raw_type, now):
    old = {**packs.recognise(_old()), **now}
    assert packs.waiting([old]) == []
    assert not packs.settle(old, raw_type, _normalized({**RAW, "type": raw_type}))
    assert old == {**_old(), **now}


def test_a_delete_for_everyone_takes_the_old_text_with_it():
    record = packs.recognise(_old())
    copies = [dict(record)]
    chat = {"messages": {"messages": {"records": copies}}, "lastMessage": dict(record)}
    window = SimpleNamespace(
        chats={JID: chat}, _normalize_jid=lambda jid: jid, _schedule_set_chats=lambda: None,
        _uncount_revoked_unread=lambda *a: None,
        _msg_bg_executor=SimpleNamespace(submit=lambda *a: None), db=None)
    window._revoke_stored_copies = lambda *a: MessageEventsMixin._revoke_stored_copies(window, *a)
    revoke = {**_old(), "messageType": "protocolMessage",
              "message": {"protocolMessage": {"type": "REVOKE"}}}
    assert MessageEventsMixin._apply_remote_revoke(window, record, revoke, JID)
    for left in (record, copies[0], chat["lastMessage"]):
        assert left["messageType"] == "protocolMessage" and THUMBNAIL not in repr(left)


def test_a_pack_still_says_what_it_answers_and_that_it_was_forwarded():
    context = {"stanzaId": "Q", "quotedMessage": {"conversation": "hi"}, "isForwarded": True}
    old = packs.recognise({**_old(), "messageType": "extendedTextMessage", "message": {
        "extendedTextMessage": {"text": THUMBNAIL, "contextInfo": context}}})
    new = _normalized({**RAW, "contextInfo": context, "isForwarded": True})
    for pack in (old, new):
        assert is_message_forwarded(pack)
        assert MessageRenderingMixin._get_context_info(None, pack)["stanzaId"] == "Q"
        assert _extract_context_info(pack)["stanzaId"] == "Q"


def test_a_message_the_engine_calls_a_text_is_never_taken_for_a_pack():
    fresh = _normalized({**RAW, "type": "chat"})
    assert packs.recognise(copy.deepcopy(fresh)) == fresh
    assert packs.IS_TEXT not in _normalized({**RAW, "type": "chat", "body": "hi"})


def test_what_really_was_a_text_is_given_back_and_never_asked_again():
    old = packs.recognise(_old())
    raw = {**RAW, "type": "chat"}
    assert packs.settle(old, "chat", _normalized(raw))
    assert old["message"] == {"conversation": THUMBNAIL}
    assert old["messageType"] == "conversation"
    again = copy.deepcopy(old)
    assert packs.recognise(again) == old


def test_an_answer_that_says_nothing_changes_nothing():
    old = packs.recognise(_old())
    before = copy.deepcopy(old)
    assert not packs.settle(old, "unknown", {"messageType": "unknown", "message": {}})
    assert old == before


def test_every_read_of_the_database_gives_a_pack_and_the_row_is_not_rewritten(tmp_path):
    async def go():
        db = DatabaseManager(str(tmp_path / "m.db"), b"0" * 43 + b"=")
        await db.connect()
        try:
            await db.insert_message(JID, _old())
            page = await db.get_messages(JID)
            row = await (await (await db._ensure_conn()).execute(
                "SELECT message_type, message_json FROM messages")).fetchone()
            return page, row["message_type"], db._decrypt_json(row["message_json"])
        finally:
            await db.close()
    page, stored_type, stored = asyncio.run(go())
    assert page[0]["messageType"] == "stickerPackMessage"
    assert stored_type == "conversation" and stored["message"] == {"conversation": THUMBNAIL}


def _rows_after(tmp_path, change):
    """The stored (message, status) rows after `change(db)` and then the late save."""
    async def go():
        db = DatabaseManager(str(tmp_path / "m.db"), b"0" * 43 + b"=")
        await db.connect()
        try:
            await db.insert_message(LID, _old())
            await change(db)
            await db.settle_old_sticker_packs(
                [JID, LID], {"P1": ("sticker-pack", _normalized(RAW))})
            rows = await (await (await db._ensure_conn()).execute(
                "SELECT remote_jid, status, message_type, message_json FROM messages")).fetchall()
            return [(r["remote_jid"], r["status"], r["message_type"],
                     db._decrypt_json(r["message_json"])["message"]) for r in rows]
        finally:
            await db.close()
    return asyncio.run(go())


def test_the_details_go_into_the_row_that_exists_and_touch_nothing_else(tmp_path):
    (jid, status, kind, message), = _rows_after(
        tmp_path, lambda db: db.update_message_status(LID, "P1", 4))
    assert (jid, status, kind) == (LID, 4, "stickerPackMessage")
    assert message["stickerPackMessage"]["name"] == "Cats"


def test_a_row_deleted_before_the_save_does_not_come_back(tmp_path):
    assert _rows_after(tmp_path, lambda db: db.delete_message(LID, "P1")) == []


def test_a_row_revoked_before_the_save_stays_revoked(tmp_path):
    gone = {"protocolMessage": {"type": "REVOKE"}}
    (_, _, kind, message), = _rows_after(tmp_path, lambda db: db.insert_message(
        LID, {**_old(), "messageType": "protocolMessage", "message": gone}))
    assert (kind, message) == ("protocolMessage", gone)


class _Window(OldStickerPacksMixin):
    def __init__(self, records, answers, connected=True):
        self.chats = {JID: {"remoteJid": JID, "messages": {"messages": {"records": records}}}}
        self.answers, self.asked, self.saved, self.repainted = answers, [], [], 0
        self._wa_connected = connected
        self.ws = SimpleNamespace(_normalize_wpp_message=_normalized)
        self.db = SimpleNamespace(
            settle_old_sticker_packs=lambda jids, found: self.saved.append((jids, found)))
        self._msg_bg_executor = SimpleNamespace(submit=lambda fn, *a: fn(*a))
        self.conversations_panel = SimpleNamespace(
            conversation=copy.deepcopy(self.chats[JID]),
            refresh_active_conversation_messages=self._repaint)

    def _repaint(self):
        self.repainted += 1

    def _schedule_set_chats(self):
        pass

    def _sticker_source(self, chat, key):
        return {"messageId": key["id"]}

    def _request_message_by_id(self, serialized):
        self.asked.append(serialized)
        answer = self.answers.get(serialized)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture(autouse=True)
def _inline(monkeypatch):
    class Now:
        def __init__(self, target, args=(), **kw):
            self.run = lambda: target(*args)

        def start(self):
            self.run()
    monkeypatch.setattr(mixin_module.threading, "Thread", Now)
    monkeypatch.setattr(mixin_module.wx, "CallAfter", lambda fn, *a: fn(*a))


def test_opening_a_conversation_reads_its_old_packs_once_and_saves_them_together():
    records = [packs.recognise(_old(i)) for i in ("P1", "P2", "P3", "P4")] + [_old("T", "hi")]
    window = _Window(records, {"P1": RAW, "P2": {**RAW, "filename": "Dogs"},
                               "P3": {}, "P4": None})
    window.refresh_old_sticker_packs(JID, records)
    assert window.asked == ["P1", "P2", "P3", "P4"]
    (jids, saved), = window.saved
    assert JID in jids
    assert [fetched["message"]["stickerPackMessage"]["name"]
            for _type, fetched in saved.values()] == ["Cats", "Dogs"]
    assert window.repainted == 1
    # the panel holds its own copy of the conversation
    shown = window.conversations_panel.conversation["messages"]["messages"]["records"]
    assert shown[0]["message"]["stickerPackMessage"]["name"] == "Cats"
    window.refresh_old_sticker_packs(JID, records)
    assert len(window.asked) == 4


def test_offline_asks_for_nothing_and_tries_again_later():
    records = [packs.recognise(_old())]
    window = _Window(records, {"P1": RAW}, connected=False)
    window.refresh_old_sticker_packs(JID, records)
    assert window.asked == []
    window._wa_connected = True
    window.refresh_old_sticker_packs(JID, records)
    assert window.asked == ["P1"]


def test_a_request_that_got_no_answer_is_made_again_and_the_others_are_kept():
    records = [packs.recognise(_old(i)) for i in ("P1", "P2")]
    window = _Window(records, {"P1": TimeoutError(), "P2": RAW})
    window.refresh_old_sticker_packs(JID, records)
    assert [list(found) for _jids, found in window.saved] == [["P2"]]
    window.answers["P1"] = RAW
    window.refresh_old_sticker_packs(JID, records)
    assert window.asked == ["P1", "P2", "P1"] and packs.waiting(records) == []


def test_one_page_asks_for_a_bounded_number():
    records = [packs.recognise(_old(f"P{n}")) for n in range(60)]
    window = _Window(records, {})
    window.refresh_old_sticker_packs(JID, records)
    # the newest ones, where the cursor is
    assert window.asked == [f"P{n}" for n in range(60 - window._OLD_PACKS_PER_PAGE, 60)]
