"""The ring of a call against late, repeated and simultaneous events: whatsmeow's events
(calls.py) and the call layer (call_media.py) wired together, as a session does."""
import threading
from types import SimpleNamespace as N

import pytest

import calls
from call_media import CallMedia
from test_calls import meta, node, offer, phone_accept

START = 1700000001


@pytest.fixture
def wired(monkeypatch):
    from neonize import events

    handlers, sent, timers, clock = {}, [], [], [START]
    client = N(event=lambda event: lambda callback: handlers.setdefault(event, callback))

    def emit(key, value):
        sent.append((key, value["data"]["id"], value["data"]["state"]))

    media = CallMedia("t", N(answer=lambda _: True, hangup=lambda _: True,
                             read_audio=lambda *_: None), emit, lambda lid: "")
    session = N(name="t", me="5511888@s.whatsapp.net", lid="", emit=emit, call_media=media)
    monkeypatch.setattr(calls.time, "time", lambda: clock[0])
    monkeypatch.setattr(calls.threading, "Timer",
                        lambda *args: timers.append(args) or N(start=lambda: None))
    ends = []
    monkeypatch.setattr(calls, "record_end", lambda s, e, data, *rest: ends.append((data, rest[-1])))
    calls.register_events(client, session)
    return N(media=media, sent=sent, ends=ends, timers=timers, clock=clock,
             fire=lambda name, e: handlers[getattr(events, name)](client, e),
             states=lambda: {state for _, _, state in sent})


def terminate(reason=""):
    return N(basicCallMeta=meta("C1"), reason=reason, data=node())


def ring_and_end_on_the_phone(w):
    w.fire("CallOfferEv", offer(ts=w.clock[0]))
    w.fire("CallTerminateEv", terminate("accepted_elsewhere"))
    w.media.handle({"ev": "end", "call": "C1", "reason": "accepted_elsewhere"})


def ring_again(w):
    w.clock[0] += 120
    w.fire("CallOfferEv", offer(ts=w.clock[0]))
    w.sent.clear()


def test_the_limit_of_the_first_ring_leaves_the_second_alone(wired):
    ring_and_end_on_the_phone(wired)
    _, first_limit, first = wired.timers[-1]
    ring_again(wired)
    _, second_limit, second = wired.timers[-1]
    first_limit(*first)
    assert wired.sent == []
    second_limit(*second)
    assert wired.states() == {"NOT_ANSWERED"}


def test_a_second_ring_nobody_answers_is_not_told_as_answered_elsewhere(wired):
    ring_and_end_on_the_phone(wired)
    wired.fire("CallAcceptEv", phone_accept("C1"))      # late, as seen on 2026-12-28
    ring_again(wired)
    wired.media.handle({"ev": "end", "call": "C1", "reason": ""})
    wired.fire("CallTerminateEv", terminate())
    assert wired.states() == {"ENDED"}


def test_both_notices_of_an_end_say_the_same_when_they_cross(wired):
    """The call layer tells the end while the other notice is being put together."""
    wired.fire("CallOfferEv", offer(ts=START))
    wired.fire("CallAcceptEv", phone_accept("C1"))
    wired.sent.clear()
    answered_here = wired.media.answered_here

    def crossing(call_id):
        other = threading.Thread(target=wired.media.handle,
                                 args=({"ev": "end", "call": "C1", "reason": ""},))
        other.start()
        other.join(10)
        return answered_here(call_id)

    wired.media.answered_here = crossing
    wired.fire("CallTerminateEv", terminate())
    assert len(wired.sent) > 2 and wired.states() == {"HANDLED_REMOTELY"}


def test_the_phones_answer_ends_the_ring_when_this_clock_is_behind(wired):
    wired.clock[0] = 1699999998                         # phone_accept says 1700000000
    wired.fire("CallOfferEv", offer(ts=1700000000))
    wired.timers.clear()
    wired.fire("CallAcceptEv", phone_accept("C1"))
    (wait, end_ring, args), = wired.timers
    assert wait == calls.ACCEPT_SETTLE
    end_ring(*args)
    assert "HANDLED_REMOTELY" in wired.states()


def test_a_second_end_still_knows_the_group_call_nobody_named(wired, monkeypatch):
    """Filed without its offer it reads as a private call of the caller."""
    monkeypatch.setattr(calls, "resolve_multiparty_group", lambda *args: "")
    wired.fire("CallOfferEv", offer(node("offer", children=[node("group_info")]), ts=START))
    wired.fire("CallAcceptEv", phone_accept("C1"))
    for _ in range(3):
        wired.fire("CallTerminateEv", terminate())
    assert len(wired.ends) == 3
    assert all(calls.group_unknown(known, data) for data, known in wired.ends)


@pytest.mark.parametrize("server_ts, live", [
    (1000, True), (1000 + calls.RING_LIMIT - 1, True), (1000 - calls.RING_LIMIT, False), (0, False)])
def test_what_still_speaks_of_a_ring(server_ts, live):
    assert calls.is_live_signal(server_ts, 1000) is live
