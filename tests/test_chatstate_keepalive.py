"""Our own typing/recording state is repeated while it goes on."""
from types import SimpleNamespace

from core.chatstate_keepalive import (
    INTERVAL_SECONDS, TYPING_IDLE_SECONDS, ChatStateKeepalive)
from main_window.chat_actions import ChatActionsMixin

JID = "5511999999999@s.whatsapp.net"


class _Clock:
    def __init__(self):
        self.now = 0.0
        self.timers = []

    def call_later(self, ms, fn):
        timer = SimpleNamespace(ms=ms, fn=fn, stopped=False)
        timer.Stop = lambda: setattr(timer, "stopped", True)
        self.timers.append(timer)
        return timer

    def advance(self, seconds):
        self.now += seconds
        timer = self.timers[-1]
        if not timer.stopped:
            timer.fn()


def _make():
    clock, sent = _Clock(), []
    keep = ChatStateKeepalive(lambda *a: sent.append(a), clock.call_later, lambda: clock.now)
    return keep, clock, sent


def test_recording_is_repeated_every_interval_until_stopped():
    keep, clock, sent = _make()
    keep.start("recording", JID, False)
    assert clock.timers[0].ms == INTERVAL_SECONDS * 1000
    clock.advance(INTERVAL_SECONDS)
    clock.advance(INTERVAL_SECONDS)
    assert sent == [("recording", JID, True, False)] * 2
    keep.stop("recording")
    clock.advance(INTERVAL_SECONDS)  # the queued tick of a stopped schedule
    assert len(sent) == 2


def test_typing_repeats_while_keys_arrive_then_pauses_when_idle():
    keep, clock, sent = _make()
    keep.start("typing", JID, False)
    clock.now = INTERVAL_SECONDS - 1
    keep.touch("typing", JID, False)  # a keystroke just before the tick
    clock.advance(1)
    assert sent == [("typing", JID, True, False)]
    clock.advance(INTERVAL_SECONDS)  # nothing typed since
    assert sent[-1] == ("typing", JID, False, False)
    assert len(clock.timers) == 2  # nothing left to repeat


def test_a_keystroke_after_idle_sends_typing_again():
    keep, clock, sent = _make()
    keep.start("typing", JID, False)
    clock.advance(INTERVAL_SECONDS)
    assert sent[-1][2] is False
    keep.touch("typing", JID, False)
    assert sent[-1] == ("typing", JID, True, False)
    clock.advance(INTERVAL_SECONDS)
    assert sent[-1][2] is False  # idle again


def test_idle_threshold_is_below_the_interval():
    assert TYPING_IDLE_SECONDS < INTERVAL_SECONDS


def test_send_chat_state_posts_once_and_arms_the_keepalive(monkeypatch):
    import main_window.chat_actions as ca
    posted = []
    timers = []
    monkeypatch.setattr(ca.wx, "CallLater", lambda ms, fn: timers.append(fn) or SimpleNamespace(Stop=lambda: None))
    stub = SimpleNamespace(_post_chat_state=lambda *a: posted.append(a), _shutting_down=False)
    for name in ("_chat_state_keepalive", "_send_chat_state"):
        setattr(stub, name, getattr(ChatActionsMixin, name).__get__(stub))
    stub.send_recording_status = ChatActionsMixin.send_recording_status.__get__(stub)
    stub.send_recording_status(JID, True, False)
    assert posted == [("recording", JID, True, False)]
    timers[-1]()
    assert posted[-1] == ("recording", JID, True, False)
    stub.send_recording_status(JID, False, False)
    assert posted[-1] == ("recording", JID, False, False)
    assert len(posted) == 3
