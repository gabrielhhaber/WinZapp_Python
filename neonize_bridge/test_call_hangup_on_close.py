"""Closing a session hangs up the calls this client is in, while there is still a
connection to say so (call_media_ownership.hang_up_ours, server.Session.stop)."""
import threading
import time
from types import SimpleNamespace

import pytest

import call_media_ownership as ownership
import server
import session_lifecycle as sl
from test_call_media import FakeCalls, media


class Layer(FakeCalls):
    """A call layer that ends a call as the native one does: with an event."""
    def __init__(self, order=None):
        super().__init__()
        self.order = [] if order is None else order
        self.media = None

    def hangup(self, call_id):
        # as meowcaller does: the end is reported before the others are told
        self.media.handle({"ev": "end", "call": call_id, "reason": "hangup"})
        self.sending(call_id)
        self.order.append(("hangup", call_id))      # it went out
        return super().hangup(call_id)

    def sending(self, call_id):
        """The write of the hang-up; a test makes it slow."""


def layered(order=None):
    layer = Layer(order)
    m, sent = media(layer)
    layer.media = m
    m.finished = []
    m.on_finished = m.finished.append
    return m, layer


def outgoing(m):
    return m.dial("5511999990000@c.us")


def answered(m):
    m.remember_offer({"id": "IN1", "peerJid": "5511999990000@c.us"})
    assert m.answer("IN1")
    return "IN1"


def answered_group(m):
    m.remember_offer({"id": "G1", "peerJid": "1@lid", "groupJid": "1@g.us"})
    assert m.answer("G1")
    return "G1"


@pytest.mark.parametrize("enter", [outgoing, answered, answered_group])
def test_a_call_placed_or_answered_here_is_ended_and_recorded(enter):
    m, layer = layered()
    call_id = enter(m)
    m.hang_up_ours()
    assert layer.hung == [call_id] and not m.knows(call_id)
    assert [info["id"] for info in m.finished] == [call_id]


def test_a_call_still_ringing_here_is_left_to_the_other_devices():
    m, layer = layered()
    m.remember_offer({"id": "IN1", "peerJid": "5511999990000@c.us"})
    m.hang_up_ours()
    assert layer.hung == [] and m.knows("IN1")


def test_a_call_answered_before_and_ringing_again_is_left_to_the_other_devices():
    """A group call keeps its id: left and ringing again, it is not a call this
    client is in, and hanging it up would refuse it on every device."""
    m, layer = layered()
    call_id = answered_group(m)
    m.handle({"ev": "end", "call": call_id, "reason": "hangup"})
    m.remember_offer({"id": "G1", "peerJid": "1@lid", "groupJid": "1@g.us"})
    m.hang_up_ours()
    assert layer.hung == [] and m.knows("G1")


def test_a_hang_up_still_being_sent_and_its_record_hold_the_disconnection():
    """The end event comes first; the socket must outlive the hang-up itself and
    the record of the call, which the phone's history gets over it."""
    order, sent, recorded = [], threading.Event(), threading.Event()
    sending, recording = threading.Event(), threading.Event()
    m, layer = layered(order)

    def send(call_id):
        sending.set()
        sent.wait(10)
    layer.sending = send

    def record():
        recording.set()
        recorded.wait(10)
        order.append("record")

    def finished(info):
        thread = threading.Thread(target=record, daemon=True)
        thread.start()
        return thread
    m.on_finished = finished
    m.HANGUP_LIMIT = 10
    outgoing(m)
    closing = threading.Thread(target=session(order, m).stop, daemon=True)
    closing.start()
    assert sending.wait(10) and recording.wait(10)
    assert order == [] and not m.knows("OUT1")          # ended here, not told yet
    second = threading.Thread(target=session(order, m).stop, daemon=True)
    second.start()                                      # nor does another close cut it
    sent.set()
    m._hangups["OUT1"]._thread.join(10)
    assert order == [("hangup", "OUT1")]                # the record is still going out
    recorded.set()
    closing.join(10)
    second.join(10)
    assert order[:2] == [("hangup", "OUT1"), "record"] and order.count("disconnect") == 2


@pytest.mark.parametrize("refusal", [False, RuntimeError("no such call")])
def test_a_call_the_layer_no_longer_has_costs_no_wait(refusal):
    m, layer = layered()
    outgoing(m)

    def hangup(call_id):
        if isinstance(refusal, Exception):
            raise refusal
        return refusal
    layer.hangup = hangup
    started = time.monotonic()
    m.hang_up_ours(limit=30)
    assert time.monotonic() - started < 10


@pytest.mark.parametrize("refusal", [False, RuntimeError("no socket")])
def test_a_hang_up_that_could_not_be_sent_still_records_the_call(refusal, monkeypatch):
    """With the network down the call layer refuses the hang-up, but it has
    ended the call: its event, which comes on another thread, writes the record."""
    monkeypatch.setattr(ownership._Hangup, "REFUSED_WAIT", 10)
    m, layer = layered()
    outgoing(m)
    asked = threading.Event()

    def hangup(call_id):
        asked.set()
        if isinstance(refusal, Exception):
            raise refusal
        return refusal
    layer.hangup = hangup

    def pump():
        asked.wait(10)
        m._hangups["OUT1"]._thread.join(10)             # refused, and only then the event
        m.handle({"ev": "end", "call": "OUT1", "reason": "hangup"})
    threading.Thread(target=pump, daemon=True).start()
    m.hang_up_ours(limit=30)
    m.close()
    assert [info["id"] for info in m.finished] == ["OUT1"]


def test_a_call_placed_while_closing_is_ended():
    m, layer = layered()
    m.hang_up_ours()
    outgoing(m)
    assert layer.hung == ["OUT1"] and not m.knows("OUT1")


@pytest.mark.parametrize("enter", ["answer", "join_ongoing", "join_link"])
def test_a_call_answered_or_joined_while_closing_is_ended_without_audio(enter):
    m, layer = layered()
    layer.join_ongoing = lambda call_id, creator, video=False: {"call": call_id}
    layer.join_link = lambda link, video=False: {"call": "L1", "waiting": False, "admin": True}
    started = []
    m._start_audio = lambda call_id, claim: started.append(call_id)
    m.hang_up_ours()
    if enter == "answer":
        m.remember_offer({"id": "IN1", "peerJid": "5511999990000@c.us"})
        assert m.answer("IN1")
    elif enter == "join_ongoing":
        m.join_ongoing("G1", "100:27@lid", "1203@g.us")
    else:
        m.join_link("https://call.whatsapp.com/voice/T")
    assert len(layer.hung) == 1 and not m.knows(layer.hung[0]) and started == []


def test_every_call_is_ended_even_when_one_fails():
    m, layer = layered()
    first, second = answered(m), outgoing(m)
    whole = layer.hangup

    def hangup(call_id):
        if call_id == first:
            raise RuntimeError("no socket")
        return whole(call_id)
    layer.hangup = hangup
    m.hang_up_ours(limit=10)
    assert layer.hung == [second]


def test_a_connection_that_does_not_answer_holds_the_close_for_the_limit_only():
    m, layer = layered()
    outgoing(m)
    release, asked = threading.Event(), []

    def hangup(call_id):
        asked.append(call_id)
        release.wait(10)
    layer.hangup = hangup
    started = time.monotonic()
    m.hang_up_ours(limit=0.1)
    m.hang_up_ours(limit=30)                # the second close shares the first one's limit
    assert time.monotonic() - started < 10
    assert asked == ["OUT1"]
    release.set()


def test_nothing_is_asked_of_a_closed_layer():
    m, layer = layered()
    outgoing(m)
    m.close()
    m.hang_up_ours()
    assert layer.hung == []


def session(order, call_media):
    s = SimpleNamespace(call_media=call_media, _lifecycle_lock=threading.RLock(), me="1", lid="2",
                        urlcode=None, pending_events=SimpleNamespace(clear=lambda: None), lifecycle=SimpleNamespace(end=lambda status: order.append(("end", status))),
                        client=SimpleNamespace(disconnect=lambda: order.append("disconnect"),
                                               stop=lambda: order.append("stop"),
                                               logout=lambda: order.append("logout")))
    s.stop = lambda status=None: server.Session.stop(s, status)
    return s


def test_stop_hangs_up_before_it_disconnects():
    order = []
    m, _ = layered(order)
    outgoing(m)
    session(order, m).stop()
    assert order == [("hangup", "OUT1"), ("end", None), "disconnect", "stop"]


def test_a_second_close_never_finds_a_hang_up_that_has_not_started(monkeypatch):
    """Let in just before the first close starts the hang-up, it used to join a
    thread not started yet, give up waiting and disconnect first."""
    order, start = [], ownership._Hangup.start
    m, _ = layered(order)
    outgoing(m)
    second = threading.Thread(target=session(order, m).stop, daemon=True)

    def start_late(hangup):
        second.start()
        second.join(0.2)                    # it can only wait for the lock here
        start(hangup)
    monkeypatch.setattr(ownership._Hangup, "start", start_late)
    session(order, m).stop()
    second.join(10)
    assert order[0] == ("hangup", "OUT1") and order.count("disconnect") == 2


def test_logging_out_hangs_up_before_the_account_is_unlinked():
    order = []
    m, _ = layered(order)
    outgoing(m)
    server.Session.leave(session(order, m))
    assert order == [("hangup", "OUT1"), "logout", ("end", sl.CLOSED), "disconnect", "stop"]


def test_the_session_closes_whatever_the_calls_do():
    order = []

    def broken():
        raise RuntimeError("calls")
    session(order, SimpleNamespace(hang_up_ours=broken, close=lambda: order.append("media"))).stop()
    session(order, None).stop()
    assert order == [("end", None), "media", "disconnect", "stop", ("end", None), "disconnect", "stop"]
