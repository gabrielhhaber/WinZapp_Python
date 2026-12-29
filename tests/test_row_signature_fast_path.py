"""row_context_signature() reads a record once, and is never cached.

It runs for every message on every background refresh (20000 messages: 50 ms
when it asked reply_context() and is_message_forwarded() one after the other).
The fast path must say the same thing as that reading, so the previous
implementation is kept here as the reference and compared over random records.

No cache, on purpose: the records are plain dicts that sync, edits, quote
recovery and kept_context change in place, with no version to compare, so a
cache keyed by the dict could only be right until the next in-place change,
which is the very case the fingerprint exists to see. The tests below pin that
a signature follows an in-place change, a replacement and a late quote.
"""

import random

from core.message_labels import LABEL_FIELD, message_label
from core.utils import CONTEXT_SUB_KEYS, is_message_forwarded, quoted_message_text
from ui.conversation_panel import row_reading as rr
from ui.conversation_panel.row_signature import reply_context, row_context_signature


def _previous_row_context_signature(msg: dict) -> tuple:
    """row_context_signature() as it was before the single pass."""
    ctx = reply_context(msg)
    quote = ()
    stanza = participant = ""
    if isinstance(ctx, dict):
        stanza = ctx.get("stanzaId") or ""
        participant = ctx.get("participant") or ""
        quoted = ctx.get("quotedMessage")
        if isinstance(quoted, dict):
            quote = (tuple(sorted(str(k) for k in quoted)), quoted_message_text(quoted),
                     quoted.get("text") or "", str(quoted.get("type") or ""),
                     tuple(quoted.get("mentionedJid") or quoted.get("mentionedJidList") or ()))
    return (stanza, participant, quote, bool(is_message_forwarded(msg)),
            msg.get("replyCount") or 0, message_label(msg))


def _random_context(rnd):
    kind = rnd.random()
    if kind < 0.15:
        return rnd.choice([None, "text", 5, [], {}])
    ctx = {}
    if rnd.random() < 0.6:
        ctx["stanzaId"] = rnd.choice(["Q1", "Q2", "", None])
    if rnd.random() < 0.6:
        ctx["participant"] = rnd.choice(["a@s.whatsapp.net", "", None])
    if rnd.random() < 0.5:
        ctx["isForwarded"] = rnd.choice([True, False, 1, 0, None])
    if rnd.random() < 0.6:
        ctx["quotedMessage"] = rnd.choice([
            {"conversation": "words"}, {"conversation": ""}, {}, None, "str", {"imageMessage": {}},
            {"type": "image", "caption": "cap"}, {"text": "t", "mentionedJid": ["x@s.whatsapp.net"]},
            {"extendedTextMessage": {"text": "deep"}}, {"mentionedJidList": ["y"]}])
    return ctx


def _random_record(rnd):
    msg = {"key": {"id": f"I{rnd.randrange(10 ** 6)}"}}
    shape = rnd.random()
    if shape < 0.1:
        msg["message"] = rnd.choice([None, "text", 5, []])
    else:
        body = {}
        if rnd.random() < 0.5:
            body["conversation"] = "hello"
        for key in rnd.sample(CONTEXT_SUB_KEYS + ("reactionMessage", "protocolMessage"), rnd.randrange(0, 4)):
            sub = rnd.choice([{}, {"text": "x"}, None, "s"])
            if isinstance(sub, dict) and rnd.random() < 0.8:
                sub = dict(sub, contextInfo=_random_context(rnd))
            body[key] = sub
        msg["message"] = body
    if rnd.random() < 0.3:
        msg["contextInfo"] = _random_context(rnd)
    if rnd.random() < 0.2:
        msg["replyCount"] = rnd.choice([0, 3, None, "2"])
    if rnd.random() < 0.2:
        msg[LABEL_FIELD] = rnd.choice(["Work", "  ", "", None, 5, " x "])
    return msg


def test_the_single_pass_says_what_the_two_readings_said():
    rnd = random.Random(20261229)
    seen = set()
    for _ in range(20000):
        msg = _random_record(rnd)
        assert row_context_signature(msg) == _previous_row_context_signature(msg), msg
        seen.add(row_context_signature(msg)[3:] == (False, 0, ""))
    assert seen == {True, False}        # both the plain and the busy rows were drawn


def test_a_plain_message_has_the_shared_tuple():
    msg = {"key": {"id": "A"}, "messageType": "conversation", "message": {"conversation": "hi"}}
    assert row_context_signature(msg) == ("", "", (), False, 0, "")
    assert row_context_signature(msg) is row_context_signature(dict(msg))


def test_the_first_context_of_the_list_wins_as_before():
    both = {"message": {
        "videoMessage": {"contextInfo": {"stanzaId": "V"}},
        "imageMessage": {"contextInfo": {"stanzaId": "I"}}}}
    assert row_context_signature(both)[0] == "I" == _previous_row_context_signature(both)[0]
    with_top = dict(both, contextInfo={"stanzaId": "TOP"})
    assert row_context_signature(with_top)[0] == "TOP"


# -- never stale ------------------------------------------------------------

def _reply(quote="original"):
    return {"key": {"id": "R"}, "messageType": "extendedTextMessage", "message": {
        "extendedTextMessage": {"text": "answer", "contextInfo": {
            "stanzaId": "Q", "participant": "a@s.whatsapp.net",
            "quotedMessage": {"conversation": quote}}}}}


def test_a_record_changed_in_place_gives_a_new_signature():
    msg = _reply()
    before = row_context_signature(msg)
    msg["message"]["extendedTextMessage"]["contextInfo"]["quotedMessage"]["conversation"] = "edited"
    assert row_context_signature(msg) != before
    msg["replyCount"] = 2
    assert row_context_signature(msg)[4] == 2
    msg["message"]["extendedTextMessage"]["contextInfo"]["isForwarded"] = True
    assert row_context_signature(msg)[3] is True


def test_a_replaced_record_gives_the_new_signature_even_at_the_same_address():
    records = [_reply("one")]
    first = row_context_signature(records[0])
    records[0] = _reply("two")
    assert row_context_signature(records[0]) != first


def test_a_quote_recovered_later_is_seen():
    msg = _reply("")
    empty = row_context_signature(msg)
    msg["message"]["extendedTextMessage"]["contextInfo"]["quotedMessage"] = {"conversation": "recovered"}
    assert row_context_signature(msg) != empty
    del msg["message"]["extendedTextMessage"]["contextInfo"]
    assert row_context_signature(msg) == ("", "", (), False, 0, "")


# -- what "Read more" cuts --------------------------------------------------

def _remainder_by_characters(line, limit):
    """row_remainder() as it was: a walk over the characters."""
    if len(line.encode("utf-16-le", "surrogatepass")) // 2 <= limit:
        return ""
    used = 0
    for index, char in enumerate(line):
        used += len(char.encode("utf-16-le", "surrogatepass")) // 2
        if used > limit:
            return line[index:]
    return ""


def test_the_remainder_of_a_row_is_what_the_character_walk_found():
    rnd = random.Random(7)
    alphabet = ["a", "b", " ", "\u00e9", "\u4e2d", "\U0001F600", "\U0001F44D", "\n"]
    for _ in range(3000):
        line = "".join(rnd.choice(alphabet) for _ in range(rnd.randrange(0, 700)))
        limit = rnd.choice([511, 1, 2, 3, 100, 510])
        assert rr.row_remainder(line, limit) == _remainder_by_characters(line, limit), (limit, line)
    assert rr.row_remainder("\U0001F600" * 300, 511) == _remainder_by_characters("\U0001F600" * 300, 511)
