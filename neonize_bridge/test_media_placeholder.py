"""Asking the phone for the media of a history message without a record (#1242)."""
import threading
from types import SimpleNamespace as N

import pytest

import media_placeholder
import media_retry

ME = "5511999990000@s.whatsapp.net"
PN = "5511888880000@s.whatsapp.net"


def test_request_jids_by_who_wrote_the_message():
    assert media_placeholder.request_jids((False, "5511888880000@c.us", "A1", ""), ME) == (PN, PN)
    assert media_placeholder.request_jids((True, "5511888880000@c.us", "A1", ""), ME) == (PN, ME)
    group = media_placeholder.request_jids(
        (False, "1203@g.us", "A1", "5511777770000@c.us"), ME)
    assert group == ("1203@g.us", "5511777770000@s.whatsapp.net")


def test_can_ask_needs_both_neonize_calls():
    assert not media_placeholder.can_ask(N())
    assert not media_placeholder.can_ask(N(build_unavailable_message_request=print))
    assert media_placeholder.can_ask(N(build_unavailable_message_request=print,
                                       send_peer_message=print))


def test_expected_only_while_waiting():
    s = N()
    assert not media_placeholder.expected(s, "A1")
    slot = media_placeholder.answers_of(s).expect("A1")
    assert media_placeholder.expected(s, "A1")
    media_placeholder.answers_of(s).deliver("A1", object())
    assert slot["event"].is_set()
    media_placeholder.answers_of(s).forget("A1", slot)
    assert not media_placeholder.expected(s, "A1")


class _Db:
    def __init__(self):
        self.raw = None

    def media_record(self, msg_id):
        return self.raw


def _session(answer):
    sent = []

    class Client:
        def build_unavailable_message_request(self, chat, sender, msg_id):
            return ("request", msg_id)

        def send_peer_message(self, request):
            sent.append(request)
            if answer:
                threading.Timer(0.05, answer, args=(s,)).start()

    s = N(client=Client(), me=ME, db=_Db())
    return s, sent


def test_ask_phone_returns_the_record_the_handler_stored(monkeypatch):
    monkeypatch.setattr(media_placeholder, "_jid", lambda text: text)

    def answer(s):
        s.db.raw = b"record"
        media_placeholder.answers_of(s).deliver("A1", object())
    s, sent = _session(answer)
    parsed = (False, "5511888880000@c.us", "A1", "")
    assert media_placeholder.ask_phone(s, parsed, timeout=30) == b"record"
    assert sent == [("request", "A1")]
    assert not media_placeholder.expected(s, "A1")


def test_ask_phone_without_an_answer_raises_and_stops_waiting(monkeypatch):
    monkeypatch.setattr(media_placeholder, "_jid", lambda text: text)
    s, _ = _session(None)
    with pytest.raises(media_retry.PhoneDidNotAnswer):
        media_placeholder.ask_phone(s, (False, "5511888880000@c.us", "A1", ""), timeout=0.1)
    assert not media_placeholder.expected(s, "A1")


@pytest.mark.parametrize(("stored", "asks"), [
    (None, True),                       # the app has it, the bridge never did
    ({"type": "ptt"}, True),
    ({"type": "image"}, True),
    ({"type": "chat"}, False),          # a text has no media to ask for
])
def test_worth_asking(stored, asks):
    assert media_placeholder.worth_asking(stored) is asks
