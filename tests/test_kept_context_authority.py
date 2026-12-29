"""kept_context never brings back content that was withdrawn or changed.

A second copy of a message is one of two things, and only the first may be
completed from the stored one:

- an INCOMPLETE REDELIVERY: the same id and the same words with fewer fields
  (a history copy whose quote was not loaded, a copy sent before the preview was
  resolved). core/kept_context.py fills in what it lacks.
- an AUTHORITATIVE CHANGE: an edit (other words, or WhatsApp's edited marker on
  a copy the stored one is not marked as), a revoke, a quote of another message.
  It replaces the stored content and nothing is restored.

The wiring is run for real where it is cheap (_apply_possible_edit() and
_apply_remote_revoke() on a stub); the sync paths in conversation_sync.py call
carry_over_known_context(), tested here on the records they pass.
"""

import copy
from types import SimpleNamespace
from unittest.mock import MagicMock

from core.kept_context import carry_over_known_context, fill_missing_context, fill_missing_quote
from main import MainWindow
from main_window import message_events

JID = "5511900000001@s.whatsapp.net"
URL = "https://a.com/x"
PREVIEW = {"title": "Page", "description": "About it", "canonicalUrl": URL, "matchedText": URL}


def _text(words=f"see {URL}", preview=None, quote=None, mid="M1", **extra):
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


def _revoke(mid="M1"):
    return {"key": {"id": mid}, "messageType": "protocolMessage",
            "message": {"protocolMessage": {"type": 3, "key": {"id": mid}}}}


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


# -- (a) an edit ------------------------------------------------------------

def test_a_live_edit_that_removes_the_link_does_not_bring_the_old_preview_back():
    stub, _ = _window()
    stored = _text(preview=PREVIEW)
    MainWindow._apply_possible_edit(stub, stored, _text("no link now"), JID)
    assert stored["message"] == {"conversation": "no link now"}
    assert stored["_edited"] is True


def test_a_live_edit_that_keeps_the_link_but_drops_the_preview_drops_it():
    """Other words: the edit event is authoritative, nothing is copied."""
    stub, _ = _window()
    stored = _text(preview=PREVIEW)
    MainWindow._apply_possible_edit(stub, stored, _text(f"look {URL}"), JID)
    assert stored["message"] == {"conversation": f"look {URL}"}


def test_the_sync_does_not_restore_a_preview_over_other_words():
    stored = [_text(preview=PREVIEW)]
    fetched = [_text("no link now")]
    assert carry_over_known_context(fetched, stored) == 0
    assert fetched[0]["message"] == {"conversation": "no link now"}


def test_the_sync_copy_marked_edited_is_authoritative_over_an_unedited_stored_one():
    """Same words, WhatsApp says edited, the stored copy never heard of the edit:
    its preview may be that of the text before it."""
    stored = [_text(preview=PREVIEW)]
    fetched = [_text(_edited=True)]
    assert carry_over_known_context(fetched, stored) == 0
    assert fetched[0]["message"] == {"conversation": f"see {URL}"}


def test_a_preview_stored_after_the_same_edit_is_still_kept():
    """Both copies are the edited one: the stored preview is the edit's own."""
    stored = [_text(preview=PREVIEW, _edited=True)]
    fetched = [_text(_edited=True)]
    assert carry_over_known_context(fetched, stored) == 1
    assert _ext(fetched[0])["title"] == "Page"


def test_a_late_copy_of_the_text_before_the_edit_adds_nothing_to_the_edited_record():
    stub, persisted = _window()
    stored = _text(preview=PREVIEW, _edited=True)
    MainWindow._apply_possible_edit(stub, stored, _text(), JID)
    assert persisted == [] and _ext(stored)["title"] == "Page"
    stored = _text(_edited=True)
    MainWindow._apply_possible_edit(stub, stored, _text(preview=PREVIEW), JID)
    assert persisted == [] and stored["message"] == {"conversation": f"see {URL}"}


def test_an_edit_with_the_same_words_that_drops_the_preview_leaves_the_stored_one():
    """Documented rule: kept_context only adds, never removes. Only a change of
    words replaces the message wholesale, so a same-words copy with fewer fields
    is an incomplete redelivery."""
    stub, _ = _window()
    stored = _text(preview=PREVIEW)
    MainWindow._apply_possible_edit(stub, stored, _text(_edited=True), JID)
    assert _ext(stored)["title"] == "Page"


# -- (b) a revoke, a deletion -----------------------------------------------

def test_a_revoked_copy_gets_nothing_and_gives_nothing():
    stored = _text(preview=PREVIEW, quote="original")
    revoked = _revoke()
    assert fill_missing_context(revoked, stored) is False
    assert fill_missing_context(stored, revoked) is False
    assert revoked == _revoke()
    assert carry_over_known_context([revoked], [stored]) == 0
    assert carry_over_known_context([stored], [revoked]) == 0


def test_a_message_being_deleted_gets_nothing_back():
    pending = _text(_delete_requested=True)
    assert fill_missing_context(pending, _text(preview=PREVIEW)) is False
    assert fill_missing_context(_text(), _text(preview=PREVIEW, _delete_requested=True)) is False
    assert pending == _text(_delete_requested=True)


def test_the_real_revoke_replaces_the_record_and_nothing_is_restored(monkeypatch):
    monkeypatch.setattr(message_events.wx, "CallAfter", lambda *a, **k: None)
    monkeypatch.setattr(message_events, "retire_message_notifications", lambda *a: None)
    monkeypatch.setattr(message_events, "chat_aliases", lambda *a: set())
    stub, persisted = _window()
    stub._uncount_revoked_unread = lambda *a: None
    stub._revoke_stored_copies = lambda *a: None
    stub._apply_remote_revoke = lambda *a: MainWindow._apply_remote_revoke(stub, *a)
    stored = _text(preview=PREVIEW, quote="original")
    MainWindow._apply_possible_edit(stub, stored, _revoke(), JID)
    assert stored["messageType"] == "protocolMessage"
    assert "extendedTextMessage" not in stored["message"] and persisted == []
    # The original text redelivered after the revoke does not bring it back.
    MainWindow._apply_possible_edit(stub, stored, _text(preview=PREVIEW, quote="original"), JID)
    assert stored["messageType"] == "protocolMessage"
    assert "extendedTextMessage" not in stored["message"]


# -- (d) the quote and the address -----------------------------------------

def test_an_edit_that_names_another_quoted_message_keeps_its_own():
    stub, _ = _window()
    stored = _text("old", quote="original")
    incoming = _text("new", quote="")
    incoming["message"]["extendedTextMessage"]["contextInfo"]["stanzaId"] = "Q2"
    MainWindow._apply_possible_edit(stub, stored, incoming, JID)
    ctx = _ext(stored)["contextInfo"]
    assert ctx["stanzaId"] == "Q2" and ctx["quotedMessage"] == {"conversation": ""}


def test_a_preview_of_another_address_than_the_words_name_is_not_restored():
    stored = _text(f"see {URL}")
    other = _text(f"see {URL}", preview=dict(PREVIEW, matchedText="https://b.com/y"))
    assert fill_missing_context(stored, other) is False
    assert stored == _text(f"see {URL}")


def test_a_preview_is_not_restored_to_words_with_no_link_at_all():
    stored = _text("no link here")
    assert fill_missing_context(stored, _text("no link here", preview=PREVIEW)) is False
    assert stored == _text("no link here")


def test_a_canonical_address_unlike_the_written_one_is_still_a_preview_of_the_link():
    """youtu.be written, youtube.com canonical: the text names a link, so it stays."""
    words = "watch https://youtu.be/abc"
    preview = {"title": "Clip", "description": "", "canonicalUrl": "https://www.youtube.com/watch?v=abc"}
    stored = _text(words)
    assert fill_missing_context(stored, _text(words, preview=preview)) is True


def test_a_quote_of_another_message_is_never_taken():
    fetched = _text("answer", quote="")
    source = _text("answer", quote="of another")
    source["message"]["extendedTextMessage"]["contextInfo"]["stanzaId"] = "Q2"
    before = copy.deepcopy(fetched)
    assert fill_missing_quote(fetched, source) is False and fetched == before


# -- the three finders of a reply's context ---------------------------------

def test_kept_context_and_the_row_read_the_context_with_one_function():
    from core import kept_context, reply_context as shared
    from ui.conversation_panel import row_signature
    assert row_signature.reply_context is shared.reply_context
    assert kept_context._context_of is shared.reply_context


def test_quote_recovery_keeps_its_own_finder_because_it_needs_the_stanza_id():
    from core import quote_recovery
    from core.reply_context import reply_context
    empty_quote = {"message": {"extendedTextMessage": {"contextInfo": {"quotedMessage": {}}}}}
    assert reply_context(empty_quote) is not None
    assert quote_recovery.reply_context(empty_quote) is None
    nested_and_top = {"contextInfo": {"stanzaId": "TOP"},
                      "message": {"extendedTextMessage": {"contextInfo": {"stanzaId": "NESTED"}}}}
    assert reply_context(nested_and_top)["stanzaId"] == "TOP"
    assert quote_recovery.reply_context(nested_and_top)["stanzaId"] == "NESTED"
