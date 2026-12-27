"""Settings > General > Notifications: how many notifications a burst may play
per second (`general.notification_burst_limit`, default 3)."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.notification_burst import (
    BANNER_ONLY_CEILING, BURST_LIMIT, BURST_LIMIT_MAX, BURST_LIMIT_MIN, CROWD_MIN,
    CROWD_WINDOW_SECONDS, SETTINGS_KEY,
    NotificationBurstLimiter, burst_limit, notification_allowed,
)
from core.utils import DEFAULT_SETTINGS

CLIENT = Path(__file__).resolve().parents[1] / "client"


def test_the_default_is_three_everywhere_it_is_written():
    shipped = json.loads((CLIENT / "data" / "settings_default.json").read_text("utf-8"))
    assert BURST_LIMIT == 3
    assert shipped["general"][SETTINGS_KEY] == BURST_LIMIT
    assert DEFAULT_SETTINGS["general"][SETTINGS_KEY] == BURST_LIMIT


@pytest.mark.parametrize("saved,expected", [
    (1, 1), (3, 3), (10, 10), (BURST_LIMIT_MAX, BURST_LIMIT_MAX),
    (0, BURST_LIMIT_MIN), (-5, BURST_LIMIT_MIN), (999, BURST_LIMIT_MAX),
    (None, BURST_LIMIT), ("7", BURST_LIMIT), (2.5, BURST_LIMIT), (True, BURST_LIMIT),
])
def test_a_saved_limit_is_kept_within_bounds(saved, expected):
    assert burst_limit({"general": {SETTINGS_KEY: saved}}) == expected


@pytest.mark.parametrize("settings", [None, {}, {"general": None}, {"general": {}}, []])
def test_settings_without_the_key_mean_the_default(settings):
    assert burst_limit(settings) == BURST_LIMIT


@pytest.mark.parametrize("limit", [1, 5])
def test_the_window_notifies_as_many_times_as_the_setting_says(limit):
    window = SimpleNamespace(settings={"general": {SETTINGS_KEY: limit}})
    answers = [notification_allowed(window) for _ in range(limit + 4)]
    assert answers == [True] * limit + [False] * 4


def test_changing_the_setting_applies_to_the_next_notification():
    now = [0.0]
    window = SimpleNamespace(settings={"general": {SETTINGS_KEY: 1}})
    window._notification_burst_limiter = NotificationBurstLimiter(1, clock=lambda: now[0])
    assert notification_allowed(window)
    assert not notification_allowed(window)
    limiter = window._notification_burst_limiter

    window.settings["general"][SETTINGS_KEY] = 4
    now[0] = 5.0                            # a new burst
    assert [notification_allowed(window) for _ in range(6)] == [True] * 4 + [False] * 2
    assert window._notification_burst_limiter is limiter

    window.settings["general"][SETTINGS_KEY] = 2
    now[0] = 10.0
    assert [notification_allowed(window) for _ in range(4)] == [True] * 2 + [False] * 2


def test_lowering_the_limit_in_the_middle_of_a_burst_keeps_it_quiet():
    now = [0.0]
    limiter = NotificationBurstLimiter(5, clock=lambda: now[0])
    assert all(limiter.allow() for _ in range(5))
    limiter.set_limit(2)
    assert not limiter.allow()


def _flood(limiter, now, chats, rate, seconds, kinds=("s.whatsapp.net", "g.us")):
    """*rate* messages a second spread over *chats* chats, half of each kind."""
    verdicts = []
    for number in range(int(rate * seconds)):
        now[0] = number / rate
        chat = number % chats
        verdicts.append(limiter.decide(f"{chat}@{kinds[chat % len(kinds)]}"))
    return verdicts


def test_a_flood_spread_thinly_over_many_chats_stays_bounded():
    # 212 notifications in 13 s, over 60 chats: each chat is under its own limit.
    now = [0.0]
    verdicts = _flood(NotificationBurstLimiter(clock=lambda: now[0]), now, 60, 212 / 13, 13)
    assert verdicts.count("full") <= 2 * CROWD_MIN
    assert verdicts.count("banner_only") <= 4 * BANNER_ONLY_CEILING   # 2 kinds, 13 s
    assert set(verdicts[60:]) <= {"refused", "banner_only"}


def test_the_crowd_ends_when_fewer_chats_write():
    now = [0.0]
    limiter = NotificationBurstLimiter(clock=lambda: now[0])
    _flood(limiter, now, 60, 16, 5, kinds=("s.whatsapp.net",))
    now[0] += CROWD_WINDOW_SECONDS
    assert limiter.decide("friend@s.whatsapp.net") == "full"


def test_a_crowd_of_groups_does_not_silence_a_private_chat():
    now = [0.0]
    limiter = NotificationBurstLimiter(clock=lambda: now[0])
    _flood(limiter, now, 60, 16, 5, kinds=("g.us",))
    assert limiter.decide("friend@s.whatsapp.net") == "full"


def test_one_busy_chat_is_never_a_crowd():
    now = [0.0]
    limiter = NotificationBurstLimiter(clock=lambda: now[0])
    for number in range(200):
        now[0] = number / 20
        limiter.decide("busy@g.us")
    assert limiter.decide("other@g.us") == "full"


def test_a_silent_banner_does_not_keep_a_chat_silent_after_its_window():
    now = [0.0]
    limiter = NotificationBurstLimiter(clock=lambda: now[0])
    for number in range(6):
        assert limiter.decide(f"{number}@s.whatsapp.net") == "full"
    assert limiter.decide("x@s.whatsapp.net") == "banner_only"
    answers = []
    for step in range(1, 6):
        now[0] = step * 0.7
        answers.append(limiter.decide("x@s.whatsapp.net"))
    assert answers[1:] == ["full"] * 4


@pytest.mark.parametrize("chats", [6, 8, 9, 12, 18])
@pytest.mark.parametrize("kinds", [("g.us",), ("s.whatsapp.net",)])
def test_a_long_flood_over_a_few_chats_goes_quiet(chats, kinds):
    now = [0.0]
    verdicts = _flood(NotificationBurstLimiter(clock=lambda: now[0]), now, chats, 16, 60,
                      kinds=kinds)
    assert verdicts.count("full") <= CROWD_MIN
    assert set(verdicts[100:]) <= {"refused", "banner_only"}


def test_nine_groups_writing_once_a_second_each_go_quiet():
    now = [0.0]
    verdicts = _flood(NotificationBurstLimiter(clock=lambda: now[0]), now, 9, 9, 600,
                      kinds=("g.us",))
    assert verdicts.count("full") <= CROWD_MIN


@pytest.mark.parametrize("chats", [1, 2])
def test_one_or_two_busy_conversations_are_not_a_crowd(chats):
    now = [0.0]
    verdicts = _flood(NotificationBurstLimiter(clock=lambda: now[0]), now, chats,
                      2 * chats, 60, kinds=("s.whatsapp.net",))
    assert set(verdicts) == {"full"}
