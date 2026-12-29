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
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from core.kept_context import carry_over_known_context, fill_missing_context, fill_missing_quote
from main import MainWindow

ROOT = Path(__file__).resolve().parents[1]
JID = "5511900000001@s.whatsapp.net"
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


def test_the_sync_runs_it_over_the_stored_and_the_live_records():
    source = (ROOT / "client/main_window/conversation_sync.py").read_text(encoding="utf-8")
    assert "carry_over_known_context(all_messages, local_records)" in source
    assert "carry_over_known_context(all_messages, live_records)" in source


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
