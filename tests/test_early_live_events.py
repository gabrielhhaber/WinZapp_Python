"""What arrives before the first sync starts waits instead of being thrown away
(core/early_live_events.py). The gate itself is in test_live_event_gate.py."""

from types import SimpleNamespace

import pytest

from core import early_live_events as early
from core import remote_group_events
from main import MainWindow


@pytest.fixture
def loop(monkeypatch):
    """wx.CallAfter as a queue; turn() runs what is queued now, no more."""
    queue = []
    monkeypatch.setattr(early.wx, "CallAfter", lambda fn, *a: queue.append((fn, a)))

    def turn():
        now, queue[:] = list(queue), []
        for fn, args in now:
            fn(*args)
        return len(now)

    def drain():
        while turn():
            pass
    return SimpleNamespace(queue=queue, turn=turn, drain=drain)


class _Window:
    """A live event funnel with nothing behind it but the order it saw."""

    def __init__(self, ready=False):
        self.ready = ready
        self.seen = []

    def _live_events_ready(self):
        return self.ready

    def event(self, name):
        if early.admit(self, lambda: self.event(name)):
            self.seen.append(name)

    def open_gate(self):
        self.ready = True
        early.release_soon(self)


def test_an_early_event_runs_once_the_gate_opens(loop):
    window = _Window()
    window.event("a")
    window.event("b")
    assert window.seen == []
    window.open_gate()
    loop.drain()
    assert window.seen == ["a", "b"]
    window.event("c")
    assert window.seen == ["a", "b", "c"] and not loop.queue


def test_a_newer_event_does_not_overtake_the_ones_waiting(loop):
    window = _Window()
    for i in range(early.BATCH + 5):
        window.event(i)
    window.open_gate()
    window.event("new")
    assert window.seen == []
    loop.turn(); loop.turn()
    window.event("newer")
    loop.drain()
    assert window.seen == [*range(early.BATCH + 5), "new", "newer"]


def test_the_event_loop_runs_between_batches(loop):
    window = _Window()
    for i in range(early.BATCH * 3):
        window.event(i)
    window.open_gate()
    loop.turn()                 # looks at the queue
    for turns in (1, 2, 3):
        loop.turn()
        assert len(window.seen) == early.BATCH * turns


def test_an_event_kept_while_the_gate_opens_is_not_left_behind(loop):
    """The sync thread opens the gate just before the event is kept."""
    window = _Window()
    early.release_soon(window)
    window.event("a")
    window.ready = True
    loop.drain()
    assert window.seen == ["a"]


def test_the_queue_is_bounded_and_loses_the_oldest(loop):
    window = _Window()
    for i in range(early.LIMIT + 3):
        window.event(i)
    window.open_gate()
    loop.drain()
    assert window.seen == list(range(3, early.LIMIT + 3))


def test_one_failing_event_does_not_stop_the_rest(loop):
    window = _Window()
    assert not early.admit(window, lambda: 1 / 0)
    window.event("b")
    window.open_gate()
    loop.drain()
    assert window.seen == ["b"]


def test_a_wipe_forgets_what_was_waiting(loop):
    window = _Window()
    early.forget(window)        # nothing yet: harmless
    window.event("a")
    early.forget(window)
    window.open_gate()
    loop.drain()
    assert window.seen == []


def test_nothing_runs_while_the_window_is_closing(loop):
    window = _Window()
    window.event("a")
    window.open_gate()
    window._shutting_down = True
    loop.drain()
    assert window.seen == []


# ── The funnels that use it ──────────────────────────────────────────────────


def _group_window():
    window = SimpleNamespace(
        ready=False, chats={}, saved=[], _schedule_set_chats=lambda: None)
    window._live_events_ready = lambda: window.ready
    window._schedule_save = lambda dirty_jid=None: window.saved.append(dirty_jid)
    window._store_group_subject = lambda jid, chat, name: chat.update(name=name)
    window.on_group_subject_updated = (
        lambda jid, name: MainWindow.on_group_subject_updated(window, jid, name))
    window.chats["1@g.us"] = {"remoteJid": "1@g.us", "name": "old"}
    return window


def test_an_early_group_rename_is_applied_later(loop):
    window = _group_window()
    window.on_group_subject_updated("1@g.us", "new")
    assert window.chats["1@g.us"]["name"] == "old"
    window.ready = True
    early.release_soon(window)
    loop.drain()
    assert window.chats["1@g.us"]["name"] == "new" and window.saved == ["1@g.us"]


def test_an_early_group_description_is_applied_later(loop):
    window = _group_window()
    remote_group_events.apply_group_update(window, "1@g.us", {"desc": "d"}, None)
    assert "groupMetadata" not in window.chats["1@g.us"]
    window.ready = True
    early.release_soon(window)
    loop.drain()
    assert window.chats["1@g.us"]["groupMetadata"]["desc"] == "d"


def test_an_early_message_comes_back_whole(loop):
    """With the arrival time on_new_message() takes out before the gate."""
    came_back = []
    window = SimpleNamespace(ready=False, on_new_message=came_back.append)
    window._live_events_ready = lambda: window.ready
    msg = {"key": {"remoteJid": "1@s.whatsapp.net", "id": "A"}, "_arrived_at": 12.5}
    MainWindow.on_new_message(window, msg)
    assert came_back == [] and "_arrived_at" not in msg
    window.ready = True
    early.release_soon(window)
    loop.drain()
    assert came_back == [msg] and msg["_arrived_at"] == 12.5
