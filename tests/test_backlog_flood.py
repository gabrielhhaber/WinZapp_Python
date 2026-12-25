"""Old messages still arriving after the sync: the list is held, the status
says so, and a burst of recent messages notifies only a few times.

Reported 2026-11-13 (Neonize, a notebook weeks behind on a slow link).
"""

import time
from types import SimpleNamespace

import pytest

from core.notification_burst import (
    BANNER_ONLY, FULL, REFUSED, NotificationBurstLimiter, notification_allowed,
)
from main_window import backlog_flood
from main_window.backlog_flood import (
    BacklogFlood, defer_list_update, held_status, is_late_message,
    note_incoming_message,
)
from tests.test_archived_chat_sound_tts import _StubMainWindow
from tests.test_historical_self_chat_guard import (
    MY_PHONE, _HistoricalStub, _historical_msg,
)
from tests.test_unread_reread_race import JID as UNREAD_JID
from tests.test_unread_reread_race import _Stub as _UnreadStub
from tests.test_unread_reread_race import _chat as _unread_chat

JID = "5511911112222@s.whatsapp.net"
NOW = 1_800_000_000


# ── BacklogFlood ────────────────────────────────────────────────────────────

def test_a_few_late_messages_are_not_a_flood():
    flood = BacklogFlood(start_count=5, start_window=3.0)
    assert not any(flood.note(t) for t in (0, 0.1, 0.2, 0.3))
    assert not flood.active


def test_late_messages_spread_out_are_not_a_flood():
    flood = BacklogFlood(start_count=5, start_window=3.0)
    assert not any(flood.note(t) for t in (0, 2, 4, 6, 8, 10))
    assert not flood.active


def test_many_late_messages_at_once_start_a_flood_once():
    flood = BacklogFlood(start_count=5, start_window=3.0)
    started = [flood.note(t / 10) for t in range(8)]
    assert started == [False] * 4 + [True] + [False] * 3
    assert flood.active and flood.count == 8


def test_a_flood_ends_only_after_the_quiet_period():
    flood = BacklogFlood(start_count=2, start_window=3.0, quiet_seconds=5.0)
    flood.note(0)
    flood.note(1)
    assert not flood.settle(5.9)
    flood.note(5.9)
    assert not flood.settle(10)
    assert flood.settle(11)
    assert not flood.active
    assert not flood.settle(20)
    # The next flood needs its own evidence.
    assert not flood.note(21)


@pytest.mark.parametrize("ts,late", [
    (NOW - backlog_flood.LATE_SECONDS - 1, True),
    (NOW - backlog_flood.LATE_SECONDS + 1, False),
    (NOW + 30, False),
    ((NOW - 3600) * 1000, True),            # milliseconds
    (NOW * 1000, False),
    (0, False), (None, False), ("x", False),
])
def test_is_late_message(ts, late):
    assert is_late_message({"messageTimestamp": ts}, NOW) is late


# ── window functions ────────────────────────────────────────────────────────

class _Window:
    def __init__(self):
        self.statuses = []
        self.rebuilds = 0
        self.i18n = SimpleNamespace(t=lambda key: f"[{key}]")

    def _set_status(self, status):
        self.statuses.append(held_status(self, status))

    def _schedule_set_chats(self):
        self.rebuilds += 1


def _old():
    return {"messageTimestamp": int(time.time()) - 86400}


@pytest.fixture
def polls(monkeypatch):
    started = []
    monkeypatch.setattr(backlog_flood, "_start_poll", started.append)
    return started


def test_flood_holds_the_list_and_the_status_then_rebuilds_once(polls, monkeypatch):
    window = _Window()
    assert not defer_list_update(window)
    for _ in range(backlog_flood.START_COUNT):
        assert note_incoming_message(window, _old())
    assert polls == [window]
    assert window.statuses == ["[updating_conversations]"]
    assert defer_list_update(window) and defer_list_update(window)
    assert window.rebuilds == 0

    backlog_flood._poll(window)             # still arriving
    assert len(polls) == 2 and window.rebuilds == 0

    monkeypatch.setattr(backlog_flood.time, "monotonic",
                        lambda base=time.monotonic(): base + backlog_flood.QUIET_SECONDS + 1)
    backlog_flood._poll(window)
    assert window.statuses[-1] == ""
    assert window.rebuilds == 1
    assert not defer_list_update(window)


def test_flood_end_without_a_held_update_rebuilds_nothing(polls, monkeypatch):
    window = _Window()
    for _ in range(backlog_flood.START_COUNT):
        note_incoming_message(window, _old())
    monkeypatch.setattr(backlog_flood.time, "monotonic",
                        lambda base=time.monotonic(): base + 60)
    backlog_flood._poll(window)
    assert window.rebuilds == 0


def test_a_specific_status_is_not_replaced_by_the_flood(polls, monkeypatch):
    window = _Window()
    window._set_status("desconectado")
    for _ in range(backlog_flood.START_COUNT):
        note_incoming_message(window, _old())
    assert window.statuses == ["desconectado"]
    # The sync round ending in the middle of the flood must not read as idle.
    window._set_status("")
    assert window.statuses[-1] == "[updating_conversations]"
    monkeypatch.setattr(backlog_flood.time, "monotonic",
                        lambda base=time.monotonic(): base + 60)
    backlog_flood._poll(window)
    assert window.statuses[-1] == ""


def test_recent_messages_never_start_a_flood(polls):
    window = _Window()
    for _ in range(50):
        assert not note_incoming_message(
            window, {"messageTimestamp": int(time.time())})
    assert polls == [] and not defer_list_update(window)


def test_no_timer_means_no_flood(monkeypatch):
    def boom(_window):
        raise RuntimeError("no wx app")
    monkeypatch.setattr(backlog_flood, "_start_poll", boom)
    window = _Window()
    for _ in range(20):
        note_incoming_message(window, _old())
    assert not defer_list_update(window)
    assert window.statuses == []


# ── on_new_message ──────────────────────────────────────────────────────────

class _CountingWindow(_StubMainWindow):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.moved = []
        self.rebuilds = 0
        self.statuses = []

    def move_chat_row_to_top(self, remote_jid):
        self.moved.append(remote_jid)
        return True

    def _schedule_set_chats(self):
        self.rebuilds += 1

    def _set_status(self, status):
        self.statuses.append(held_status(self, status))


def _message(i, ts, jid=JID):
    return {
        "key": {"remoteJid": jid, "id": f"MSG_{i}", "fromMe": False},
        "messageType": "conversation",
        "message": {"conversation": f"texto {i}"},
        "pushName": "Contato",
        "messageTimestamp": ts,
    }


def test_on_new_message_stops_moving_rows_during_a_flood(polls):
    window = _CountingWindow(open_jid="", window_active=True)
    old = int(time.time()) - 7 * 86400
    for i in range(30):
        window.on_new_message(_message(i, old + i))
    # The messages before the flood was recognised moved their row; none after.
    assert len(window.moved) == backlog_flood.START_COUNT - 1
    assert len(window.chats[JID]["messages"]["messages"]["records"]) == 30
    assert window.chats[JID]["unreadCount"] == 30
    assert window.message_foreground_sound.play_count == 0

    # A message that is really new still moves its chat during the flood.
    window.on_new_message(_message("new", int(time.time())))
    assert len(window.moved) == backlog_flood.START_COUNT


def test_a_late_reaction_does_not_rebuild_the_list_during_a_flood(polls):
    window = _CountingWindow(open_jid="", window_active=True)
    old = int(time.time()) - 7 * 86400
    for i in range(10):
        window.on_new_message(_message(i, old + i))
    assert window.rebuilds == 0
    window.on_new_message({
        "key": {"remoteJid": JID, "id": "R1", "fromMe": False},
        "messageType": "reactionMessage",
        "message": {"reactionMessage": {
            "text": "👍", "key": {"id": "MSG_1", "fromMe": False, "remoteJid": JID}}},
        "messageTimestamp": old + 20,
    })
    assert window.rebuilds == 0
    assert window._backlog_flood.list_dirty


def _start_flood(window):
    for _ in range(backlog_flood.START_COUNT):
        note_incoming_message(window, _old())
    assert backlog_flood.backlog_flood_active(window)


def test_unread_update_defers_the_list_during_a_flood(polls):
    stub = _UnreadStub(_unread_chat(t=2000))
    stub.on_chat_unread_update(UNREAD_JID, 4)
    assert stub.set_chats_calls == 1

    stub._set_status = lambda status: None
    _start_flood(stub)
    stub.on_chat_unread_update(UNREAD_JID, 6)
    assert stub.chats[UNREAD_JID]["unreadCount"] == 6      # data still updated
    assert stub.set_chats_calls == 1
    assert stub._backlog_flood.list_dirty


def test_history_events_feed_the_detector_and_hold_the_list(polls):
    rebuilds = []
    stub = _HistoricalStub(my_jid=MY_PHONE)
    stub._schedule_set_chats = lambda: rebuilds.append(1)
    stub._set_status = lambda status: None
    stub.i18n = SimpleNamespace(t=lambda key: f"[{key}]")
    group = "120363409931936700@g.us"
    for i in range(12):
        stub.on_historical_message(_historical_msg(
            group, participant="5521888888888@s.whatsapp.net", msg_id=f"H{i}"))
    # Rebuilt for the messages before the flood was recognised, never after.
    assert len(rebuilds) == backlog_flood.START_COUNT - 1
    assert len(stub.chats[group]["messages"]["messages"]["records"]) == 12


def test_a_long_flood_applies_the_held_list_once_a_minute():
    flood = BacklogFlood(start_count=2, start_window=3.0, quiet_seconds=5.0)
    flood.note(0)
    flood.note(1)
    assert not flood.flush_due(100, max_hold=60)        # nothing held
    flood.list_dirty = True
    assert not flood.flush_due(30, max_hold=60)
    assert flood.flush_due(61, max_hold=60)
    assert not flood.list_dirty
    flood.list_dirty = True
    assert not flood.flush_due(100, max_hold=60)
    assert flood.flush_due(121, max_hold=60)


def test_poll_applies_the_held_list_during_a_long_flood(polls, monkeypatch):
    window = _Window()
    _start_flood(window)
    defer_list_update(window)
    now = time.monotonic()
    flood = window._backlog_flood
    monkeypatch.setattr(backlog_flood.time, "monotonic",
                        lambda: now + backlog_flood.MAX_HOLD_SECONDS + 1)
    flood.note(now + backlog_flood.MAX_HOLD_SECONDS)    # still arriving
    backlog_flood._poll(window)
    assert window.rebuilds == 1
    assert backlog_flood.backlog_flood_active(window)
    assert defer_list_update(window)


# ── notification burst ──────────────────────────────────────────────────────

def test_limiter_lets_three_through_and_stays_quiet_for_the_burst():
    now = [0.0]
    limiter = NotificationBurstLimiter(limit=3, window=1.0, clock=lambda: now[0])
    answers = []
    for i in range(100):                    # 20 per second for 5 seconds
        now[0] = i * 0.05
        answers.append(limiter.allow())
    assert answers == [True] * 3 + [False] * 97
    now[0] += 1.0                           # the burst is over
    assert limiter.allow()


def test_limiter_never_touches_an_ordinary_conversation():
    now = [0.0]
    limiter = NotificationBurstLimiter(limit=3, window=1.0, clock=lambda: now[0])
    for i in range(50):                     # two messages a second
        now[0] = i * 0.5
        assert limiter.allow()


def test_notification_allowed_keeps_one_limiter_per_window():
    window = SimpleNamespace()
    assert [notification_allowed(window) for _ in range(5)] == [True] * 3 + [False] * 2


@pytest.mark.parametrize("active", [True, False])
def test_a_burst_of_recent_messages_from_forty_chats_notifies_six_times(active):
    window = _CountingWindow(open_jid="5521900000000@s.whatsapp.net",
                             window_active=active)
    now = int(time.time())
    for i in range(40):
        window.on_new_message(_message(i, now, jid=f"55119{i:08d}@s.whatsapp.net"))
    if active:
        assert window.message_foreground_sound.play_count == 6
        assert len(window.spoken) == 6
    else:
        # six with their sound, then silent banners up to the ceiling of twenty
        assert len(window.notification_manager.sent) == 6 + 20
    assert len(window.chats) == 40          # nothing dropped, only quiet


def test_a_burst_in_the_open_conversation_is_still_marked_read():
    window = _CountingWindow(open_jid=JID, window_active=True)
    window._last_activation_time = 0
    now = int(time.time())
    for i in range(10):
        window.on_new_message(_message(i, now))
    assert window.message_current_sound.play_count == 3
    assert window.read_marked == [(JID, True)] * 10


def test_a_muted_chat_does_not_use_up_the_limit():
    muted = "5511977776666@s.whatsapp.net"
    window = _CountingWindow(open_jid="", muted_jids=[muted], window_active=True)
    now = int(time.time())
    for i in range(20):
        window.on_new_message(_message(i, now, jid=muted))
    window.on_new_message(_message("x", now))
    assert window.message_foreground_sound.play_count == 1


# ── WhatsApp's own announcement (Neonize: offline-sync) ─────────────────────

def test_an_announced_delivery_starts_the_flood_before_any_message(polls):
    window = _Window()
    backlog_flood.note_offline_sync(window, "started", 1500)
    assert polls == [window]
    assert window.statuses == ["[updating_conversations]"]
    assert defer_list_update(window)


@pytest.mark.parametrize("state,messages", [
    ("started", 0), ("started", backlog_flood.START_COUNT - 1),
    ("completed", 0), ("other", 900),
])
def test_a_small_or_unknown_announcement_starts_nothing(polls, state, messages):
    window = _Window()
    backlog_flood.note_offline_sync(window, state, messages)
    assert polls == [] and window.statuses == []
    assert not defer_list_update(window)


def test_an_announced_delivery_survives_pauses_until_whatsapp_says_done():
    flood = BacklogFlood(quiet_seconds=5.0)
    assert flood.announce(0)
    assert not flood.announce(1)            # a second preview starts nothing new
    assert not flood.settle(30)             # a slow link pausing for half a minute
    flood.note(40)
    assert not flood.settle(40 + backlog_flood.ANNOUNCED_QUIET_SECONDS - 1)
    flood.note(90)
    flood.delivered()
    assert not flood.settle(94)             # the usual quiet period is back
    assert flood.settle(95.5)
    assert not flood.active and not flood.announced


def test_an_announcement_never_followed_by_done_still_ends():
    flood = BacklogFlood(quiet_seconds=5.0)
    flood.announce(0)
    assert not flood.settle(backlog_flood.ANNOUNCED_QUIET_SECONDS - 1)
    assert flood.settle(backlog_flood.ANNOUNCED_QUIET_SECONDS + 1)
    assert not flood.announced


def test_done_without_an_announcement_changes_nothing(polls):
    window = _Window()
    _start_flood(window)
    backlog_flood.note_offline_sync(window, "completed")
    assert backlog_flood.backlog_flood_active(window)


def test_the_socket_event_is_checked_before_it_reaches_the_window(monkeypatch):
    from core.websocket_client import WebSocketClient
    calls = []
    monkeypatch.setattr("core.websocket_client.wx.CallAfter",
                        lambda fn, *a: calls.append((fn.__name__, a[1:])))
    client = SimpleNamespace(main_window=object(), instance_name="acc",
                             _belongs_to_this_session=lambda d: d.get("session") == "acc")
    handle = WebSocketClient.on_offline_sync
    handle(client, {"session": "acc", "state": "started", "messages": 1500, "total": 1800})
    handle(client, {"session": "acc", "state": "completed", "count": 1800})
    handle(client, {"session": "other", "state": "started", "messages": 9})
    handle(client, {"session": "acc", "state": "weird", "messages": 9})
    handle(client, {"session": "acc", "state": "started", "messages": "many"})
    handle(client, "junk")
    assert calls == [
        ("note_offline_sync", ("started", 1500)),
        ("note_offline_sync", ("completed", 0)),
        ("note_offline_sync", ("started", 0)),
    ]


def test_an_announcement_without_a_timer_starts_nothing(monkeypatch):
    def boom(_window):
        raise RuntimeError("no wx app")
    monkeypatch.setattr(backlog_flood, "_start_poll", boom)
    window = _Window()
    backlog_flood.note_offline_sync(window, "started", 1500)
    assert not defer_list_update(window)
    assert not window._backlog_flood.announced
    assert window.statuses == []


def test_a_failing_periodic_rebuild_ends_the_flood_cleanly(polls, monkeypatch):
    window = _Window()
    backlog_flood.note_offline_sync(window, "started", 1500)
    assert defer_list_update(window)            # marks the list dirty
    flood = window._backlog_flood

    def boom():
        raise RuntimeError("list gone")
    window._schedule_set_chats = boom
    armed = len(polls)
    monkeypatch.setattr(
        backlog_flood.time, "monotonic",
        lambda base=time.monotonic(): base + backlog_flood.MAX_HOLD_SECONDS - 1)
    flood.flushed_at -= 2                       # the periodic flush is due
    backlog_flood._poll(window)
    assert len(polls) == armed + 1              # the timer was re-armed first
    assert not flood.active and not flood.announced
    assert not defer_list_update(window)
    assert window.statuses[-1] == ""


# ── notification burst: per chat ────────────────────────────────────────────

def _limiter(now, limit=3):
    return NotificationBurstLimiter(limit=limit, window=1.0, clock=lambda: now[0])


def test_two_busy_groups_do_not_silence_a_private_message():
    now = [0.0]
    limiter = _limiter(now)
    for i in range(60):                     # two groups at 20 messages a second
        now[0] = i * 0.025
        limiter.allow("group-a")
        limiter.allow("group-b")
    now[0] += 0.001
    assert limiter.allow("private")         # its first notification of the second
    assert limiter.allow("private")         # and the next ones within its own limit
    assert limiter.allow("private")
    assert not limiter.allow("private")


def test_each_chat_has_its_own_limit_of_three():
    now = [0.0]
    limiter = _limiter(now)
    assert [limiter.allow("a") for _ in range(5)] == [True] * 3 + [False] * 2
    assert [limiter.allow("b") for _ in range(5)] == [True] * 3 + [False] * 2


def test_many_busy_chats_together_stay_bounded():
    now = [0.0]
    limiter = _limiter(now)
    let_through = sum(limiter.allow(f"chat{n}") for n in range(40) for _ in range(5))
    assert let_through <= 15                # the ceiling over all chats: 5 times the limit


def test_a_chat_that_rarely_writes_is_heard_even_after_a_flood():
    now = [0.0]
    limiter = _limiter(now)
    for i in range(300):
        now[0] = i * 0.01
        limiter.allow("flood")
    now[0] += 0.5
    assert limiter.allow("rare")


def test_the_remembered_chats_are_bounded_and_forgotten_when_idle():
    now = [0.0]
    limiter = _limiter(now)
    for n in range(1000):
        limiter.allow(f"chat{n}")
    assert len(limiter._chats) <= 256
    now[0] = 5.0
    limiter.allow("later")
    assert len(limiter._chats) == 1


def test_notification_allowed_keeps_chats_apart():
    window = _CountingWindow(open_jid=JID, window_active=False)
    assert [notification_allowed(window, "a") for _ in range(4)] == [True] * 3 + [False]
    assert notification_allowed(window, "b")


@pytest.mark.parametrize("limit", [1, 3])
@pytest.mark.parametrize("chats", [10, 20, 50, 100])
def test_many_chats_at_once_get_sound_for_the_first_few_and_a_banner_up_to_the_ceiling(limit, chats):
    now = [0.0]
    limiter = _limiter(now, limit)
    verdicts = [limiter.decide(f"55{n:010d}@s.whatsapp.net") for n in range(chats)]
    assert verdicts.count(FULL) == min(chats, limit * 2)
    assert verdicts.count(BANNER_ONLY) == min(max(0, chats - limit * 2), 20)
    assert verdicts[:limit * 2] == [FULL] * min(chats, limit * 2)       # the first ones keep their sound
    assert len(limiter._chats) <= 256


@pytest.mark.parametrize("groups", [10, 20, 50, 100, 1000])
def test_a_private_message_after_any_number_of_groups_is_heard(groups):
    now = [0.0]
    limiter = _limiter(now)
    for n in range(groups):
        limiter.decide(f"1203{n:010d}@g.us")
    assert limiter.decide("5511911112222@s.whatsapp.net") == FULL


def test_the_seventh_chat_gets_a_silent_banner_and_the_twenty_seventh_none():
    now = [0.0]
    limiter = _limiter(now)
    verdicts = [limiter.decide(f"chat{n}@s.whatsapp.net") for n in range(27)]
    assert verdicts[5] == FULL and verdicts[6] == BANNER_ONLY
    assert verdicts[25] == BANNER_ONLY and verdicts[26] == REFUSED


def test_the_sixteenth_notification_in_a_second_is_refused():
    now = [0.0]
    limiter = _limiter(now)
    full = 0
    for round_ in range(5):
        for n in range(6):
            full += limiter.decide(f"chat{n}@s.whatsapp.net") == FULL
    assert full <= 15


def test_a_chat_given_a_silent_banner_does_not_get_a_sound_one_message_later():
    now = [0.0]
    limiter = _limiter(now)
    for n in range(7):
        limiter.decide(f"chat{n}@s.whatsapp.net")
    assert limiter.decide("chat6@s.whatsapp.net") == BANNER_ONLY


def test_after_a_quiet_second_everything_is_heard_again():
    now = [0.0]
    limiter = _limiter(now)
    for n in range(40):
        limiter.decide(f"chat{n}@s.whatsapp.net")
    now[0] = 1.5
    assert limiter.decide("chat0@s.whatsapp.net") == FULL
