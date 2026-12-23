"""A message goes to the number's current @lid, not to an old account's.

Reported: a contact's messages from WinZapp opened a second conversation that
WhatsApp marked as belonging to the old account, and stayed at one tick.
"""
import threading

import pytest

from core import send_lid
from main_window.chat_aliases import link_alias

PHONE = "5511900000001@s.whatsapp.net"
OLD = "111@lid"
NEW = "222@lid"


class _Owner:
    wpp_server, wpp_port, token = "http://127.0.0.1", 6300, "t"

    def __init__(self, lid=OLD):
        self._lid_to_phone, self._phone_to_lid = {lid: PHONE}, {PHONE: lid}
        self.registered = []

    def register_jid_mapping(self, lid, phone):
        self.registered.append((lid, phone))
        link_alias(self, lid, phone)


class _Response:
    def __init__(self, body, status=200):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


@pytest.fixture
def answers(monkeypatch):
    """WhatsApp's number -> @lid answer, from a worker thread's point of view."""
    calls = []
    answer = {"response": _Response({"lid": {"_serialized": NEW}})}

    def get(url, **_kwargs):
        calls.append(url)
        if isinstance(answer["response"], Exception):
            raise answer["response"]
        return answer["response"]

    monkeypatch.setattr(send_lid, "api_get", get)
    monkeypatch.setattr(send_lid, "on_main_thread", lambda: False)
    return calls, answer


def test_a_stale_lid_is_replaced_and_relearned(answers):
    calls, _ = answers
    owner = _Owner()
    assert send_lid.confirmed_send_jid(owner, OLD) == NEW
    assert owner.registered == [(NEW, PHONE)]
    assert owner._phone_to_lid[PHONE] == NEW
    assert calls[0].endswith("/contact/pn-lid/5511900000001@c.us")


def test_a_confirmed_pair_is_asked_once(answers):
    calls, _ = answers
    owner = _Owner()
    send_lid.confirmed_send_jid(owner, OLD)
    assert send_lid.confirmed_send_jid(owner, NEW) == NEW
    assert len(calls) == 1


def test_the_old_lid_learned_again_is_checked_again(answers):
    calls, _ = answers
    owner = _Owner()
    send_lid.confirmed_send_jid(owner, OLD)
    link_alias(owner, OLD, PHONE)  # the echo, or a lookup, of the old account
    assert send_lid.confirmed_send_jid(owner, OLD) == NEW
    assert len(calls) == 2


@pytest.mark.parametrize("failure", [
    _Response({}, status=404), _Response({"lid": None}), OSError("down"),
])
def test_without_an_answer_the_cache_is_kept_and_asked_again(answers, failure):
    calls, answer = answers
    answer["response"] = failure
    owner = _Owner()
    assert send_lid.confirmed_send_jid(owner, OLD) == OLD
    assert send_lid.confirmed_send_jid(owner, OLD) == OLD
    assert len(calls) == 2 and not owner.registered


@pytest.mark.parametrize("destination", [
    "", "5511900000001@c.us", "120363000000000000@g.us", "999@lid",
])
def test_nothing_else_is_asked_about(answers, destination):
    calls, _ = answers
    assert send_lid.confirmed_send_jid(_Owner(), destination) == destination
    assert not calls


def test_the_window_thread_never_asks(monkeypatch):
    monkeypatch.setattr(send_lid, "api_get", lambda *a, **k: pytest.fail("asked"))
    assert threading.current_thread() is threading.main_thread()
    assert send_lid.confirmed_send_jid(_Owner(), OLD) == OLD


def test_the_confirmed_pairs_are_bounded(answers, monkeypatch):
    monkeypatch.setattr(send_lid, "MAX_CONFIRMED", 2)
    owner = _Owner()
    for n in range(4):
        phone, lid = f"55119{n}@s.whatsapp.net", f"{n}@lid"
        owner._lid_to_phone, owner._phone_to_lid = {lid: phone}, {phone: lid}
        answers[1]["response"] = _Response({"lid": lid})
        send_lid.confirmed_send_jid(owner, lid)
    assert len(owner._confirmed_send_lids) == 2


@pytest.mark.parametrize("body", [
    {"lid": {"_serialized": NEW}}, {"response": {"lid": NEW}}, {"lidJid": "222:5@lid"},
])
def test_the_answer_forms(body):
    assert send_lid.lid_from_pn_lid(body) == NEW
