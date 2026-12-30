"""A row keeps its link preview and its quoted excerpt however it is written.

The preview (title, domain, description WhatsApp resolved) and the excerpt of
the message a reply answers are read from the stored record by one renderer,
whether the list is built whole, repainted in place after a reaction or a
star, or extended by an older page. What differed was around that renderer:

* the fingerprint that decides whether the open list needs writing again did
  not cover the quote, the forwarded mark, the comment count or the label, so
  a record that gained or lost one kept its old row on screen;
* changing the preview options in Settings left the open rows as they were,
  and an older page then mixed rows of both options (the reuse key of
  message_rows did not know the options);
* the link panel read the whole row, so an address inside the description of
  a preview was offered as a link of the message;
* the preview was joined to the text with a full stop whatever came before it
  ("Great page!. text");
* a photo's caption or a reply's quote past the 511 units the classic list
  reports had no "Ler mais", and the remainder was cut by characters, not by
  the units the control counts.

No wx window: the unbound methods run against stubs, as in the neighbours.
"""

import types
from pathlib import Path

import pytest

from core.link_preview import message_link_preview, preview_fields
from core.link_preview_reading import (
    POSITION_AFTER, POSITION_BEFORE, VERBOSITY_BRIEF, VERBOSITY_DETAILED, format_link_preview,
    preview_options_changed, reading_options,
)
from core.utils import link_preview_text
from ui.conversation_panel import row_reading as rr
from ui.conversation_panel.message_rows import _render_mode
from ui.conversation_panel.row_signature import reply_context, row_context_signature
from ui.conversations import ConversationsPanel

ROOT = Path(__file__).resolve().parents[1]


# ── one function reads the three fields ────────────────────────────────────

@pytest.mark.parametrize("source, expected", [
    ({"title": "T", "description": "D", "canonicalUrl": "https://a.com"},
     {"title": "T", "description": "D", "canonicalUrl": "https://a.com"}),
    ({"title": "T", "matchedText": "https://a.com"},
     {"title": "T", "description": "", "canonicalUrl": "https://a.com"}),
    ({"description": "D"}, {"title": "", "description": "D"}),
    ({"canonicalUrl": "https://a.com"}, {}),
    ({"title": "  ", "description": "", "canonicalUrl": "https://a.com"}, {}),
    ({"title": None, "description": 5}, {}),
    (None, {}),
    ("text", {}),
])
def test_preview_fields_reads_the_three_fields(source, expected):
    assert preview_fields(source) == expected


def test_the_stored_preview_is_read_through_the_same_function():
    msg = {"message": {"extendedTextMessage": {
        "text": "x", "title": " T ", "description": "D", "matchedText": "https://a.com"}}}
    assert message_link_preview(msg) == {
        "title": "T", "description": "D", "canonicalUrl": "https://a.com",
        "matchedText": "https://a.com"}
    assert message_link_preview({"message": {"extendedTextMessage": {"text": "x"}}}) == {}


# ── no stray punctuation, nothing said twice, nothing added where it is off ──

TITLES = ["Page", "Great page!", "Is it?", "Done.", "Wait\u2026", "Smile \U0001F642", 'He said "wow!"',
          "Offers,", "Wow! \U0001F60A", "Page!\u200f", "Full\uff0e"]
TEXTS = ["", "see https://a.com/x", "Visit.", "Hello!", "two\nlines https://a.com/x", "\U0001F600"]


@pytest.mark.parametrize("title", TITLES)
@pytest.mark.parametrize("text", TEXTS)
@pytest.mark.parametrize("position", [POSITION_BEFORE, POSITION_AFTER])
@pytest.mark.parametrize("verbosity", [VERBOSITY_BRIEF, VERBOSITY_DETAILED])
def test_the_preview_is_joined_without_stray_marks(title, text, position, verbosity):
    ext = {"title": title, "description": "About it.", "canonicalUrl": "https://www.a.com/x"}
    out = format_link_preview(ext, text, position, verbosity)
    for bad in ("..", "!.", "?.", "\u2026.", ". .", ".  ", ",.", '".', "\U0001F60A.", "\u200f.", "\uff0e."):
        assert bad not in out, (bad, out)
    assert not out.startswith((". ", " ")) and not out.endswith(". .")
    assert out.count(title) == 1
    if text:
        assert out.count(text) == 1
    assert ("About it." in out) == (verbosity == VERBOSITY_DETAILED)


def test_the_text_that_ended_a_sentence_is_not_given_a_second_full_stop():
    ext = {"title": "Great page!", "description": "", "canonicalUrl": "https://a.com"}
    assert format_link_preview(ext, "Hello", POSITION_BEFORE, VERBOSITY_BRIEF) == (
        "Great page! a.com. Hello")
    assert format_link_preview(ext, "Visit.", POSITION_AFTER, VERBOSITY_BRIEF) == (
        "Visit. Great page! a.com")


def test_the_preview_is_never_added_where_the_user_turned_it_off():
    ext = {"title": "Page", "description": "About", "canonicalUrl": "https://a.com"}
    mw = types.SimpleNamespace(settings={"user_interface": {"show_link_previews": False}})
    assert link_preview_text(ext, "see https://a.com", mw) == "see https://a.com"
    assert link_preview_text(ext, "", mw) == ""


@pytest.mark.parametrize("ext, text, expected", [
    ({"title": "Title", "description": "Desc", "canonicalUrl": "https://a.com"}, "https://a.com",
     "Title. a.com. Desc. https://a.com"),
    # A part the text already holds is not read again.
    ({"title": "Title", "description": "Desc", "canonicalUrl": "https://a.com"}, "Title https://a.com",
     "a.com. Desc. Title https://a.com"),
    ({"title": "Same one", "description": "Same one", "canonicalUrl": "https://b.com"}, "go",
     "Same one. b.com. go"),
    ({"title": "", "description": "Only desc", "canonicalUrl": ""}, "go", "Only desc. go"),
    # Nothing resolved: the address alone is no preview.
    ({"title": "", "description": "", "canonicalUrl": "https://a.com"}, "https://a.com",
     "https://a.com"),
])
def test_partial_and_duplicate_data_read_each_word_once(ext, text, expected):
    mw = types.SimpleNamespace(settings={"user_interface": {
        "link_preview_position": "before", "link_preview_verbosity": "detailed"}})
    assert link_preview_text(ext, text, mw) == expected


# ── the options a row was written under ────────────────────────────────────

def _panel(ui):
    return types.SimpleNamespace(main_window=types.SimpleNamespace(settings={"user_interface": ui}))


@pytest.mark.parametrize("change", [
    {"show_link_previews": False},
    {"link_preview_position": "after"},
    {"link_preview_verbosity": "brief"},
])
def test_rows_written_under_other_preview_options_are_not_reused(change):
    ui = {}
    panel = _panel(ui)
    before = _render_mode(panel)
    ui.update(change)
    assert _render_mode(panel) != before


def test_a_custom_reading_order_is_part_of_the_reuse_key():
    settings = {"user_interface": {}, "speech_content": {}}
    panel = types.SimpleNamespace(main_window=types.SimpleNamespace(settings=settings))
    before = _render_mode(panel)
    from ui.conversation_panel.row_order import FIELDS
    settings["speech_content"]["message_row_order"] = list(reversed(FIELDS))
    assert _render_mode(panel) != before


def test_unknown_option_values_read_as_the_defaults():
    assert reading_options({"user_interface": {"link_preview_position": "x"}}) == (
        True, POSITION_BEFORE, VERBOSITY_DETAILED)
    assert reading_options(None) == (True, POSITION_BEFORE, VERBOSITY_DETAILED)


@pytest.mark.parametrize("change", [
    {"show_link_previews": False},
    {"link_preview_position": "after"},
    {"link_preview_verbosity": "brief"},
])
def test_a_changed_preview_option_is_noticed_when_settings_are_saved(change):
    settings = {"user_interface": {}}
    before = reading_options(settings)
    assert preview_options_changed(before, settings) is False
    settings["user_interface"].update(change)
    assert preview_options_changed(before, settings) is True


def test_an_unrelated_or_unknown_value_is_no_change():
    settings = {"user_interface": {"link_preview_position": "sideways", "other": 1}}
    before = reading_options(settings)
    settings["user_interface"]["link_preview_position"] = "before"      # reads as the default too
    settings["user_interface"]["other"] = 2
    assert preview_options_changed(before, settings) is False
    assert preview_options_changed(list(before), settings) is False


def test_the_settings_window_repaints_on_its_own_flag_not_the_sender_numbers_one():
    """The window has no wx-free seam: only that it takes the options before
    saving and compares them through the function is read from its source."""
    source = (ROOT / "client/ui/dialogs/settings_dialog.py").read_text(encoding="utf-8")
    body = source[source.index("def _apply_values"):]
    taken = body.index("old_preview_options = link_preview_reading_options(")
    compared = body.index("preview_changed = preview_options_changed(old_preview_options")
    assert taken < body.index("to_save(self, \"general\")") < compared
    assert "(sender_numbers_changed or preview_changed) and not (" in body


# ── the fingerprint of the list covers what a row reads of a reply ─────────

def _reply(quote="original", **extra):
    msg = {"key": {"id": "R1", "fromMe": False}, "messageType": "extendedTextMessage",
           "message": {"extendedTextMessage": {"text": "answer"}},
           "contextInfo": {"stanzaId": "Q1", "participant": "a@s.whatsapp.net"}}
    if quote is not None:
        msg["contextInfo"]["quotedMessage"] = {"conversation": quote}
    msg.update(extra)
    return msg


def test_the_context_is_found_wherever_the_record_keeps_it():
    nested = {"messageType": "imageMessage", "message": {"imageMessage": {
        "contextInfo": {"stanzaId": "Q"}}}}
    assert reply_context(nested) == {"stanzaId": "Q"}
    assert reply_context(_reply())["stanzaId"] == "Q1"
    assert reply_context({"message": "not a dict"}) is None
    assert reply_context({"message": {"conversation": "x"}}) is None


def test_a_quoted_photo_and_a_quoted_video_are_not_the_same_row():
    photo, video = _reply(), _reply()
    photo["contextInfo"]["quotedMessage"] = {"type": "image"}
    video["contextInfo"]["quotedMessage"] = {"type": "video"}
    assert row_context_signature(photo) != row_context_signature(video)


def test_the_same_record_has_the_same_signature():
    assert row_context_signature(_reply()) == row_context_signature(_reply())


@pytest.mark.parametrize("changed", [
    _reply(quote="edited quote"),
    _reply(quote=None),
    _reply(replyCount=3),
    _reply(_label="Work"),
    _reply(contextInfo={"stanzaId": "Q1", "participant": "b@s.whatsapp.net",
                        "quotedMessage": {"conversation": "original"}}),
    _reply(contextInfo={"stanzaId": "Q1", "participant": "a@s.whatsapp.net", "isForwarded": True,
                        "quotedMessage": {"conversation": "original"}}),
])
def test_what_a_row_reads_of_a_reply_changes_the_signature(changed):
    from core.message_labels import LABEL_FIELD
    if "_label" in changed:
        changed[LABEL_FIELD] = changed.pop("_label")
    assert row_context_signature(changed) != row_context_signature(_reply())


class _SignatureStub:
    _messages_signature = ConversationsPanel._messages_signature
    _get_message_content = staticmethod(lambda msg: "answer")
    _extract_timestamp = staticmethod(lambda msg: 1)

    def __init__(self, records):
        self.conversation = {"remoteJid": "g@g.us", "messages": {"messages": {"records": records}}}
        self._first_unread_msg_id = None
        self._pending_open_unread = 0


def test_a_record_that_gained_its_quote_makes_the_list_write_the_row_again():
    """Failed before: the body and status were equal, so the old row stayed."""
    without, with_quote = _reply(quote=None), _reply()
    old = _SignatureStub([without])._messages_signature()
    new = _SignatureStub([with_quote])._messages_signature()
    assert old != new
    assert ConversationsPanel._signature_changed_ids(old, new) == {"R1"}


# ── the link panel offers the message's own addresses ──────────────────────

class _LinksStub:
    _message_own_links = ConversationsPanel._message_own_links
    _extract_links = staticmethod(ConversationsPanel._extract_links)

    def _render_message_line(self, msg, **kwargs):
        return "Photo, caption https://caption.example/a"


def test_an_address_in_the_preview_description_is_not_a_link_of_the_message():
    msg = {"messageType": "extendedTextMessage", "message": {"extendedTextMessage": {
        "text": "look https://real.example/a", "title": "T",
        "description": "mirror at https://other.example/b and www.third.example",
        "canonicalUrl": "https://real.example/a"}}}
    assert _LinksStub()._message_own_links(msg) == ["https://real.example/a"]


@pytest.mark.parametrize("record_type", ["extendedTextMessage", "conversation"])
def test_a_message_taken_back_offers_no_link_whatever_body_the_record_keeps(record_type):
    msg = {"messageType": record_type, "message": {
        "conversation": "see https://gone.example/a",
        "extendedTextMessage": {"text": "see https://gone.example/a"},
        "protocolMessage": {"type": 3, "key": "ID"}}}
    assert _LinksStub()._message_own_links(msg) == []


def test_the_tombstone_of_a_revoked_text_has_no_words():
    """_apply_remote_revoke() turns the record into a protocolMessage; even with
    a body left in it, it is not a text record."""
    from ui.conversation_panel.text_helpers import message_body_text
    msg = {"messageType": "protocolMessage", "message": {
        "conversation": "see https://gone.example/a", "protocolMessage": {"type": 3}}}
    assert message_body_text(msg) == ""


def test_a_message_waiting_for_its_delete_for_everyone_still_offers_its_links():
    """Its content is still here until the answer comes (core/message_stage.py)."""
    msg = {"messageType": "conversation", "_delete_requested": "pending",
           "message": {"conversation": "see https://still.example/a"}}
    assert _LinksStub()._message_own_links(msg) == ["https://still.example/a"]


def test_a_caption_still_gives_its_links_from_the_row():
    msg = {"messageType": "imageMessage", "message": {"imageMessage": {"caption": "x"}}}
    assert _LinksStub()._message_own_links(msg) == ["https://caption.example/a"]


# ── what the classic list cuts is read by "Ler mais" ───────────────────────

def test_the_remainder_is_counted_in_the_units_the_control_cuts():
    assert rr.row_remainder("short") == ""
    assert rr.row_remainder("x" * 511) == ""
    assert rr.row_remainder("x" * 520) == "x" * 9
    # An emoji outside the BMP is two units: 510 + 2 passes the limit by one,
    # so the control shows the first half of it and the rest starts there.
    line = "x" * 510 + "\U0001F600" + "tail"
    assert rr.row_remainder(line) == "\U0001F600tail"
    assert rr.row_remainder("\U0001F600" * 300).startswith("\U0001F600")
    assert len(rr.row_remainder("\U0001F600" * 300)) == 300 - 255


@pytest.mark.parametrize("msg_type", ["imageMessage", "documentMessage", "extendedTextMessage"])
def test_any_long_row_offers_the_rest_not_only_text_rows(msg_type):
    shown = []

    class _Button:
        def Show(self):
            shown.append(True)

        def Hide(self):
            shown.append(False)

    stub = types.SimpleNamespace(
        _message_list_mode="classic",
        _sorted_messages=[{"messageType": msg_type, "key": {"id": "A"}}],
        _is_separator=lambda msg: False,
        _render_message_line=lambda msg: "Photo, " + "caption " * 80 + ", mensagem citada: end",
        _LIST_CTRL_TEXT_LIMIT=511,
        _read_more_btn=_Button(),
        conversation_panel=types.SimpleNamespace(Layout=lambda: None),
    )
    ConversationsPanel._update_read_more_button(stub, 0)
    assert shown == [True]
    assert stub._read_more_remainder.endswith("mensagem citada: end")


# ── the excerpt and the preview survive every reading profile ──────────────

PARTS = {
    "body": "Page. a.com. About it. see https://a.com/x", "sender": "Ana", "replying_to": "",
    "hide_sender": False, "system": False, "time": "10:30", "status": "Read",
    "edited": "Edited", "forwarded_suffix": "Forwarded", "starred_suffix": "Starred",
    "quoted": "quoted message: the excerpt", "reactions": "Reactions: \U0001F44D, 1 total.",
    "pinned": "", "starred_prefix": "", "forwarded_prefix": "", "comments": "",
    "label": "", "position": "", "upload": "",
}


def _orders():
    from ui.conversation_panel.row_order import FIELDS
    return [None, tuple(FIELDS), tuple(reversed(FIELDS))]


@pytest.mark.parametrize("profile", rr.PROFILES)
@pytest.mark.parametrize("order", _orders())
@pytest.mark.parametrize("pauses", [frozenset(), frozenset({rr.QUOTED_LINE, rr.REACTIONS_LINE}),
                                    frozenset({rr.AFTER_MESSAGE})])
@pytest.mark.parametrize("limit", [None, 511])
def test_no_reading_profile_drops_the_excerpt_the_preview_or_the_reactions(
        profile, order, pauses, limit):
    line = rr.compose_row_line(dict(PARTS), profile, custom_order=order, pauses=pauses,
                               max_units=limit)
    for piece in ("About it.", "the excerpt", "1 total"):
        assert line.count(piece) == 1, (piece, line)
    assert "\n\n" not in line and ",," not in line and ". ." not in line
