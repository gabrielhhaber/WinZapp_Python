"""What arrives before the first sync starts waits instead of being thrown away
(core/early_live_events.py). The gate itself is in test_live_event_gate.py."""

from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest

from core import early_live_events as early
from core import (remote_chat_clear, remote_chat_delete, remote_chat_timer, remote_group_events,
                  remote_message_delete, remote_message_pin, remote_message_star)
from core.message_stars import remote_star_state
from main import MainWindow


@pytest.fixture
def loop(monkeypatch):
    """wx's two queues. What CallAfter queues while queued events run is run in
    the same turn, as wx does; what CallLater sets waits for the next one."""
    queue, timers = [], []
    monkeypatch.setattr(early.wx, "CallAfter", lambda fn, *a: queue.append((fn, a)))
    monkeypatch.setattr(early.wx, "CallLater",
                        lambda ms, fn, *a: timers.append((fn, a)), raising=False)
    monkeypatch.setattr(early, "BATCH_SECONDS", 60)

    def turn():
        queue.extend(timers)
        timers.clear()
        ran = 0
        while queue:
            fn, args = queue.pop(0)
            fn(*args)
            ran += 1
        return ran

    def drain():
        while turn():
            pass
    return SimpleNamespace(queue=queue, timers=timers, turn=turn, drain=drain)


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
    assert window.seen == ["a", "b", "c"] and not loop.queue and not loop.timers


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


def test_a_slow_batch_stops_early(loop, monkeypatch):
    window = _Window()
    for i in range(3):
        window.event(i)
    monkeypatch.setattr(early, "BATCH_SECONDS", 0)
    window.open_gate()
    loop.turn()
    loop.turn()
    assert window.seen == [0]
    loop.drain()
    assert window.seen == [0, 1, 2]


def test_a_change_that_ran_at_once_runs_again_after_what_was_waiting(loop):
    window = _Window()
    early.repeat_after_waiting(window, lambda: 1 / 0)       # nothing waits
    window.event("message")

    def deleted():
        window.seen.append("deleted")
        early.repeat_after_waiting(window, deleted)

    deleted()
    window.event("later")
    window.open_gate()
    loop.drain()
    assert window.seen == ["deleted", "message", "deleted", "later"]


def test_an_event_kept_while_the_gate_opens_is_not_left_behind(loop):
    """The sync thread opens the gate just before the event is kept."""
    window = _Window()
    early.release_soon(window)
    window.event("a")
    window.ready = True
    loop.drain()
    assert window.seen == ["a"]


def test_the_queue_is_bounded_and_says_what_it_lost(loop, caplog):
    window = _Window()
    for i in range(early.LIMIT + 3):
        window.event(i)
    window.open_gate()
    loop.drain()
    assert window.seen == list(range(3, early.LIMIT + 3))
    assert "3 kept event(s) dropped" in caplog.text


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


@pytest.mark.parametrize("method", ["on_chat_pin_update", "on_chat_archive_update"])
def test_the_last_of_two_chat_changes_wins(loop, method):
    """Pinned while the chat was missing, unpinned once the sync had made it."""
    window = SimpleNamespace(chats={}, _pinned_chats=set(), archived=[], _lid_to_phone={},
                             _phone_to_lid={}, ready=False)
    window._live_events_ready = lambda: window.ready
    window._normalize_jid = lambda jid: jid
    window._resolve_chat_for_event = lambda jid: (jid, window.chats.get(jid))
    window._set_archived_state = lambda jid, archived: window.archived.append(archived)
    window._schedule_save = window._schedule_set_chats = lambda **kw: None
    window._save_pinned_chats = lambda *a: None
    window.settings, window.db = {}, None
    setattr(window, method, lambda jid, on: getattr(MainWindow, method)(window, jid, on))
    early.admit(window, lambda: None)
    getattr(window, method)("1@g.us", True)
    window.chats["1@g.us"] = {"remoteJid": "1@g.us"}
    getattr(window, method)("1@g.us", False)
    window.ready = True
    early.release_soon(window)
    loop.drain()
    if method == "on_chat_pin_update":
        assert window._pinned_chats == set()
    else:
        assert window.archived[-1] is False


# ── Changes that run at once and are repeated ────────────────────────────────

CHAT = "1@g.us"


CHANGES = {
    "message deleted": (
        lambda w: remote_message_delete.apply_message_deleted(w, CHAT, "M"),
        lambda w: _records(w) == []),
    "chat deleted": (
        lambda w: remote_chat_delete.apply_chat_deleted(w, CHAT, 100),
        lambda w: call(CHAT) in w.delete_chat_local.mock_calls[1:]),
    "chat cleared": (
        lambda w: remote_chat_clear.apply_remote_clear(w, CHAT, 100, False),
        lambda w: _records(w) == []),
    "star": (
        lambda w: remote_message_star.apply_star_changed(
            w, CHAT, "M", remote_star_state({"star": True}, 5)),
        lambda w: _records(w)[0].get("starred") is True),
    "pin": (
        lambda w: remote_message_pin.apply_message_pin(w, CHAT, "M", True, 5, 0),
        lambda w: len(_records(w)[0]) > 3),
    "timer": (
        lambda w: remote_chat_timer.apply_chat_timer(w, CHAT, 60, 5),
        lambda w: w.chats[CHAT]["ephemeralDuration"] == 60),
    "archive": (
        lambda w: MainWindow.on_chat_archive_update(w, CHAT, True),
        lambda w: call(CHAT, True) in w.on_chat_archive_update.mock_calls),
    "chat pin": (
        lambda w: MainWindow.on_chat_pin_update(w, CHAT, True),
        lambda w: call(CHAT, True) in w.on_chat_pin_update.mock_calls),
    "ack": (
        lambda w: MainWindow.on_message_status_update(w, ACK),
        lambda w: call(ACK) in w.on_message_status_update.mock_calls),
}
ACK = {"key": {"remoteJid": CHAT, "id": "M", "fromMe": True}, "status": 3}


def _records(window):
    return window.chats[CHAT]["messages"]["messages"]["records"]


@pytest.mark.parametrize("name", CHANGES)
def test_a_change_reaches_the_message_that_was_waiting(loop, name):
    """The change runs at once, before the message it is about has come in."""
    change, applied = CHANGES[name]
    window = MagicMock(chats={}, settings={}, _shutting_down=False, _early_live_events=None,
                       _lid_to_phone={}, _phone_to_lid={})
    window._normalize_jid = lambda jid: jid
    window._resolve_chat_for_event = lambda jid: (jid, window.chats.get(jid))
    window._live_events_ready.return_value = False
    window.conversations_panel.conversation = {}
    window.is_chat_locked.return_value = False

    def message():
        window.chats[CHAT] = {"remoteJid": CHAT, "messages": {"messages": {"records": [
            {"key": {"id": "M", "remoteJid": CHAT}, "messageTimestamp": 50, "message": {}}]}}}
    assert not early.admit(window, message)
    change(window)
    window._live_events_ready.return_value = True
    early.release_soon(window)
    loop.drain()
    assert applied(window)
