"""Closing a session hangs up the calls this client is in, while there is still a
connection to say so (call_media_ownership.hang_up_ours, server.Session.stop)."""
import threading
import time
from types import SimpleNamespace

import pytest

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
        self.order.append(("hangup", call_id))
        self.media.handle({"ev": "end", "call": call_id, "reason": "hangup"})
        return super().hangup(call_id)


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


def test_every_call_is_ended_even_when_one_fails():
    m, layer = layered()
    first, second = answered(m), outgoing(m)
    whole = layer.hangup

    def hangup(call_id):
        if call_id == first:
            raise RuntimeError("no socket")
        return whole(call_id)
    layer.hangup = hangup
    m.hang_up_ours(limit=0.1)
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
    m.hang_up_ours(limit=5)                 # the second close neither asks nor waits
    assert time.monotonic() - started < 3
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
                        urlcode=None, lifecycle=SimpleNamespace(end=lambda status: order.append(("end", status))),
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
