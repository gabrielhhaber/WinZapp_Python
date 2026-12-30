"""A second copy of a message never takes away its link preview or its excerpt.

A preview and the quote of a reply are fixed for the life of a message, yet a
copy of it can come without them: a history fetch whose quoted original
WhatsApp Web has not loaded (the quote's text comes back empty), a copy sent
before the preview was resolved. The sync replaced the stored record with the
server's copy, and a live redelivery with the same words was dropped as a
duplicate, so a row lost its preview or its excerpt, or never gained one.

core/kept_context.py fills in only what the target lacks; here it runs on
synthetic records, and through the real _apply_possible_edit() on a stub.
"""

import copy
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from cryptography.fernet import Fernet

import main as main_module
from core.database import DatabaseManager
from core.kept_context import (
    carry_over_known_context, fill_missing_context, fill_missing_quote, may_lack_context)
from main import MainWindow
from tests.test_absent_chat_sync_outcomes import _AbsentStub, _Resp

JID = "5511900000001@s.whatsapp.net"
SYNCED = "133041125077153@lid"
PREVIEW = {"title": "Page", "description": "About it", "canonicalUrl": "https://a.com/x"}


def _text(words="see https://a.com/x", preview=None, quote=None, mid="M1", **extra):
    ext = {"text": words}
    if preview:
        ext.update(preview)
    if quote is not None:
        ext["contextInfo"] = {"stanzaId": "Q1", "participant": "b@s.whatsapp.net",
                              "quotedMessage": {"conversation": quote}}
    if ext.keys() == {"text"}:
        return {"key": {"id": mid}, "messageType": "conversation",
                "message": {"conversation": words}, **extra}
    return {"key": {"id": mid}, "messageType": "extendedTextMessage",
            "message": {"extendedTextMessage": ext}, **extra}


def _ext(msg):
    return msg["message"]["extendedTextMessage"]


# -- the link preview -------------------------------------------------------

def test_a_plain_copy_gains_the_preview_the_other_has():
    stored = _text()
    assert fill_missing_context(stored, _text(preview=PREVIEW)) is True
    assert stored["messageType"] == "extendedTextMessage"
    assert {k: _ext(stored)[k] for k in PREVIEW} == PREVIEW
    assert _ext(stored)["text"] == "see https://a.com/x"


def test_a_preview_already_there_is_never_replaced():
    stored = _text(preview=PREVIEW)
    other = dict(PREVIEW, title="Another title")
    assert fill_missing_context(stored, _text(preview=other)) is False
    assert _ext(stored)["title"] == "Page"


def test_another_text_or_another_message_gives_nothing():
    stored = _text()
    assert fill_missing_context(stored, _text("edited words", preview=PREVIEW)) is False
    assert fill_missing_context(stored, _text(preview=PREVIEW, mid="OTHER")) is False
    assert stored == _text()


def test_an_edited_copy_from_a_sync_keeps_the_excerpt_and_not_the_preview():
    fetched = _text("edited https://a.com", quote="", _edited=True)
    stored = _text("answer https://a.com", preview=PREVIEW, quote="original")
    assert carry_over_known_context([fetched], [stored]) == 1
    assert fetched == _text("edited https://a.com", quote="original", _edited=True)


def test_a_copy_without_a_preview_changes_nothing():
    stored = _text(preview=PREVIEW)
    before = copy.deepcopy(stored)
    assert fill_missing_context(stored, _text()) is False
    assert stored == before


# -- the excerpt of a reply -------------------------------------------------

def test_an_empty_quote_gets_the_excerpt_the_other_copy_has():
    """The history copy of a reply whose original was not loaded."""
    fetched = _text("answer", quote="")
    assert fill_missing_context(fetched, _text("answer", quote="the original words")) is True
    assert _ext(fetched)["contextInfo"]["quotedMessage"] == {"conversation": "the original words"}


def test_a_reply_that_lost_its_context_altogether_gets_it_back_beside_its_mentions():
    fetched = _text("answer")
    fetched["message"] = {"extendedTextMessage": {
        "text": "answer", "contextInfo": {"mentionedJid": ["c@s.whatsapp.net"], "isForwarded": True}}}
    fetched["messageType"] = "extendedTextMessage"
    assert fill_missing_context(fetched, _text("answer", quote="original")) is True
    ctx = _ext(fetched)["contextInfo"]
    assert ctx["quotedMessage"] == {"conversation": "original"} and ctx["stanzaId"] == "Q1"
    assert ctx["mentionedJid"] == ["c@s.whatsapp.net"] and ctx["isForwarded"] is True


def test_an_excerpt_already_there_is_never_replaced_nor_taken_from_another_message():
    stored = _text("answer", quote="mine")
    assert fill_missing_context(stored, _text("answer", quote="theirs")) is False
    assert _ext(stored)["contextInfo"]["quotedMessage"] == {"conversation": "mine"}
    other = _text("answer", quote="")
    source = _text("answer", quote="of another message")
    source["message"]["extendedTextMessage"]["contextInfo"]["stanzaId"] = "Q2"
    assert fill_missing_context(other, source) is False


def test_a_quoted_photo_is_an_excerpt_too():
    stored = _text("answer", quote="")
    stored["message"]["extendedTextMessage"]["contextInfo"]["quotedMessage"] = {"imageMessage": {}}
    assert fill_missing_context(stored, _text("answer", quote="caption")) is False


def test_fill_missing_quote_is_for_a_text_record_only():
    media = {"key": {"id": "M1"}, "messageType": "imageMessage", "message": {"imageMessage": {"caption": "c"}}}
    assert fill_missing_quote(media, _text("c", quote="original")) is False


# -- the sync ---------------------------------------------------------------

def test_the_sync_keeps_what_the_stored_copy_has_and_the_server_copy_lacks():
    stored = [_text(preview=PREVIEW, mid="A"), _text("answer", quote="original", mid="B"),
              _text("same", mid="C")]
    fetched = [_text(mid="A"), _text("answer", quote="", mid="B"), _text("same", mid="C"),
               _text("only new", mid="D")]
    assert carry_over_known_context(fetched, stored) == 2
    assert _ext(fetched[0])["title"] == "Page"
    assert _ext(fetched[1])["contextInfo"]["quotedMessage"] == {"conversation": "original"}
    assert fetched[2] == _text("same", mid="C")
    assert carry_over_known_context(fetched, stored) == 0
    assert carry_over_known_context(None, None) == 0


@pytest.mark.parametrize("arrives_during_the_fetch", [False, True])
def test_a_sync_puts_the_kept_context_on_the_screen_and_in_the_database(monkeypatch, arrives_during_the_fetch):
    """The real sync, over the records stored before it asked the server and
    over those that arrived while it waited."""
    def at(msg, ts):
        msg["key"].update(remoteJid=SYNCED, fromMe=False)
        return dict(msg, messageTimestamp=ts)
    complete = [at(_text(preview=PREVIEW, mid="A"), 150), at(_text("answer", quote="original", mid="B"), 160)]
    stub = _AbsentStub(normalized=[at(_text(mid="A"), 150), at(_text("answer", quote="", mid="B"), 160)])
    known = {"remoteJid": SYNCED, "messages": {"messages": {"records": complete}}}
    if not arrives_during_the_fetch:
        stub.chats[SYNCED] = known

    def get(*args, **kwargs):
        stub.chats[SYNCED] = known
        return _Resp(200, {"response": [{"id": "x"}]})
    monkeypatch.setattr(main_module.requests, "get", get)
    chat = {"remoteJid": SYNCED, "t": 100}
    assert MainWindow.sync_chat_messages(stub, chat) is True
    written = [m for _, rows in stub.db.inserted for m in rows]
    for records in (chat["messages"]["messages"]["records"], written):
        by_id = {m["key"]["id"]: m for m in records}
        assert _ext(by_id["A"])["title"] == "Page"
        assert _ext(by_id["B"])["contextInfo"]["quotedMessage"] == {"conversation": "original"}


# -- the database, which also holds what is not in memory --------------------

def _media(kind="audioMessage", quote="original", stanza="Q1", mid="M1"):
    ctx = {"stanzaId": stanza, "participant": "b@s.whatsapp.net", "quotedMessage": {"conversation": quote}}
    return {"key": {"id": mid}, "messageType": kind, "message": {kind: {"contextInfo": ctx}}}


MEDIA = ["audioMessage", "imageMessage", "videoMessage", "stickerMessage", "documentMessage"]


async def _written(tmp_path, first, second, one_by_one):
    """What the database holds after *second* is written over *first*."""
    async with DatabaseManager(str(tmp_path / "m.db"), Fernet.generate_key()) as db:
        for msg in (first, second):
            if one_by_one:
                await db.insert_message(JID, msg)
            else:
                await db.insert_messages_batch(JID, [msg])
        rows = await db.get_messages(JID, limit=5)
    assert len(rows) == 1
    return rows[0]


@pytest.mark.parametrize("one_by_one", [True, False])
@pytest.mark.parametrize("full, bare", [
    (_text(preview=PREVIEW), _text()),
    (_text("answer", quote="original"), _text("answer", quote="")),
    (_media(), _media(quote="")),
])
@pytest.mark.asyncio
async def test_an_incomplete_copy_does_not_take_it_from_the_database(tmp_path, full, bare, one_by_one):
    arrived = copy.deepcopy(bare)
    kept = await _written(tmp_path, full, arrived, one_by_one)
    assert kept["message"] == full["message"]
    assert arrived == bare, "the record of the caller may be on the screen"


@pytest.mark.parametrize("one_by_one", [True, False])
@pytest.mark.parametrize("quote", ["", None], ids=["empty quote", "no context"])
@pytest.mark.asyncio
async def test_an_edited_reply_fetched_later_keeps_its_excerpt_in_the_database(tmp_path, quote, one_by_one):
    stored = _text("answer https://a.com", preview=PREVIEW, quote="original")
    kept = await _written(tmp_path, stored, _text("edited https://a.com", quote=quote, _edited=True), one_by_one)
    assert kept["message"] == _text("edited https://a.com", quote="original")["message"]


@pytest.mark.parametrize("one_by_one", [True, False])
@pytest.mark.asyncio
async def test_a_record_that_changes_while_it_is_copied_is_still_written(tmp_path, one_by_one):
    """Another thread adds a key to the record on the screen in the middle of the
    copy: played by a value that does it when deepcopy() reaches it."""
    arrived = _text()

    class Changing(str):
        def __deepcopy__(self, memo):
            arrived["message"]["added_meanwhile"] = True
            return str(self)
    # Inside the message: the write works on a shallow copy of the record itself.
    arrived["message"]["conversation"] = Changing(arrived["message"]["conversation"])
    kept = await _written(tmp_path, _text(preview=PREVIEW), arrived, one_by_one)
    assert _ext(kept)["title"] == "Page"


@pytest.mark.parametrize("change", [
    _text("other words https://b.com/y"),
    {"key": {"id": "M1"}, "messageType": "protocolMessage", "message": {"protocolMessage": {"type": "REVOKE"}}},
])
@pytest.mark.asyncio
async def test_an_edit_or_a_revoke_replaces_the_stored_row(tmp_path, change):
    kept = await _written(tmp_path, _text(preview=PREVIEW), copy.deepcopy(change), False)
    assert kept["message"] == change["message"]


@pytest.mark.parametrize("msg, incomplete", [
    (_text(), True), (_text(preview=PREVIEW), False), (_text("no link"), False),
    (_text("answer", quote=""), True), (_text("answer", quote="original"), False),
    (_text("edited", _edited=True), True), (_text("edited", quote="original", _edited=True), False),
    (_media(quote=""), True), (_media(), False),
    (dict(_text(), _delete_requested=True), False),
    ({"key": {"id": "M1"}, "messageType": "imageMessage", "message": {"imageMessage": {}}}, False),
    (None, False),
])
def test_only_a_copy_that_may_lack_something_reads_its_stored_row(msg, incomplete):
    assert may_lack_context(msg) is incomplete


@pytest.mark.parametrize("kind", MEDIA)
def test_a_voice_message_photo_or_sticker_keeps_what_it_answers(kind):
    fetched = _media(kind, quote="")
    assert carry_over_known_context([fetched], [_media(kind)]) == 1
    assert fetched == _media(kind)


@pytest.mark.parametrize("source", [_media(stanza="Q2"), _media("imageMessage"), _text("x", quote="original")])
def test_a_media_reply_takes_no_quote_of_another_message_or_kind(source):
    fetched = _media(quote="")
    assert fill_missing_context(fetched, source) is False
    assert fetched == _media(quote="")


def _seconds(words):
    """The thread's own time to look for a link in *words*, 30 times."""
    started = time.thread_time()
    for _ in range(30):
        assert may_lack_context(_text(words)) is False
    return time.thread_time() - started


@pytest.mark.parametrize("words", ["a-" * 30_000 + ".", "a" * 60_000 + ".", "a." * 30_000],
                         ids=["hyphens", "one word", "dots"])
def test_no_text_makes_the_search_for_a_link_expensive(words):
    """The database asks this of every message of a page at once. An expression
    that read the name before the dot took 20 times longer over the hyphens than
    over plain words, and a minute for one message with no bound on the name."""
    assert _seconds(words) < 8 * _seconds("oi tudo bem " * 5_000 + ".")


@pytest.mark.parametrize("words", ["see https://localhost", "WWW.x", "a.com/x", "пример.рф", "x@a.com"])
def test_an_address_in_any_script_may_have_a_preview(words):
    assert may_lack_context(_text(words)) is True


@pytest.mark.parametrize("words", ["Done. Next", "3.14", "v1.2", "wait...", "10:30", ""])
def test_a_full_stop_or_a_number_is_no_address(words):
    assert may_lack_context(_text(words)) is False


# -- what else the message carries -------------------------------------------

REPLY_AUDIO = {"url": "file:///a.ogg", "seconds": 3}


def test_a_preview_filled_into_a_plain_copy_keeps_the_reply_audio_beside_it():
    stored = _text()
    stored["message"]["replyAudio"] = REPLY_AUDIO
    assert fill_missing_context(stored, _text(preview=PREVIEW)) is True
    assert stored["message"]["replyAudio"] == REPLY_AUDIO
    assert "conversation" not in stored["message"]
    assert _ext(stored)["title"] == "Page"


def test_a_quote_filled_into_a_plain_copy_keeps_the_reply_audio_beside_it():
    stored = _text("answer")
    stored["message"]["replyAudio"] = REPLY_AUDIO
    assert fill_missing_quote(stored, _text("answer", quote="original")) is True
    assert stored["message"]["replyAudio"] == REPLY_AUDIO
    assert _ext(stored)["contextInfo"]["quotedMessage"] == {"conversation": "original"}


def test_an_empty_top_level_context_without_a_stanza_id_is_the_one_filled():
    """What the row reads first (row_signature.reply_context) is the one to fill."""
    fetched = _text("answer")
    fetched["contextInfo"] = {"quotedMessage": {}}
    assert fill_missing_quote(fetched, _text("answer", quote="original")) is True
    assert fetched["contextInfo"]["quotedMessage"] == {"conversation": "original"}
    assert fetched["contextInfo"]["stanzaId"] == "Q1"
    assert "extendedTextMessage" not in fetched["message"]


def test_a_context_naming_another_message_is_still_left_alone():
    fetched = _text("answer")
    fetched["contextInfo"] = {"stanzaId": "OTHER", "quotedMessage": {}}
    assert fill_missing_quote(fetched, _text("answer", quote="original")) is False
    assert fetched["contextInfo"]["quotedMessage"] == {}


# -- the live redelivery ----------------------------------------------------

def _window():
    persisted = []
    stub = SimpleNamespace(
        _apply_remote_revoke=lambda *a: False,
        _persist_and_repaint_star=lambda *a: None,
        _persist_and_repaint_edit=lambda existing, jid: persisted.append(existing),
        _msg_bg_executor=MagicMock(), db=MagicMock(),
        _schedule_set_chats=lambda: None,
        _maybe_notify_edit=lambda *a: None)
    return stub, persisted


def test_a_redelivery_with_the_same_words_brings_the_late_preview():
    stub, persisted = _window()
    stored = _text()
    MainWindow._apply_possible_edit(stub, stored, _text(preview=PREVIEW), JID)
    assert persisted == [stored] and _ext(stored)["description"] == "About it"
    assert "_edited" not in stored


def test_a_redelivery_with_nothing_new_is_still_a_duplicate():
    stub, persisted = _window()
    MainWindow._apply_possible_edit(stub, _text(preview=PREVIEW), _text(), JID)
    assert persisted == []


@pytest.mark.parametrize("kind", MEDIA)
def test_a_media_reply_delivered_again_gains_the_excerpt_it_lacked(kind):
    stub, persisted = _window()
    stored = _media(kind, quote="")
    MainWindow._apply_possible_edit(stub, stored, _media(kind), JID)
    assert stored == _media(kind) and persisted == [stored]
    MainWindow._apply_possible_edit(stub, stored, _media(kind), JID)
    assert len(persisted) == 1, "nothing new: a duplicate"


def test_an_edit_changes_the_words_and_keeps_the_excerpt():
    stub, persisted = _window()
    stored = _text("old answer", quote="original")
    MainWindow._apply_possible_edit(stub, stored, _text("new answer", mid="M1"), JID)
    assert _ext(stored)["text"] == "new answer"
    assert _ext(stored)["contextInfo"]["quotedMessage"] == {"conversation": "original"}
    assert stored["_edited"] is True and persisted == [stored]


def test_an_edit_that_states_its_own_excerpt_wins():
    stub, _ = _window()
    stored = _text("old", quote="original")
    MainWindow._apply_possible_edit(stub, stored, _text("new", quote="restated"), JID)
    assert _ext(stored)["contextInfo"]["quotedMessage"] == {"conversation": "restated"}


def test_an_edit_of_a_message_with_no_excerpt_adds_none():
    stub, _ = _window()
    stored = _text("old")
    MainWindow._apply_possible_edit(stub, stored, _text("new"), JID)
    assert stored["message"] == {"conversation": "new"} and stored["messageType"] == "conversation"
