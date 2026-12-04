"""'Stay online' setting: presence follows the computer, not the WinZapp window."""
from core.away_mode import away_from_computer, stay_online_enabled
from core.online_presence_diagnostics import PresenceDiagnostics
from core import system_idle


def decide(**flags):
    values = dict(connected=True, token=True, shutdown=False, background=False,
                  hidden=False, shown=True, iconized=False, active=True)
    return PresenceDiagnostics().decide(**{**values, **flags}, now=0)


def test_setting_is_off_by_default():
    assert stay_online_enabled({}) is False
    assert stay_online_enabled({"stay_online_in_background": True}) is True


def test_window_state_is_ignored_when_staying_online():
    for flag, value in (("hidden", True), ("background", True), ("iconized", True),
                        ("active", False), ("shown", False)):
        assert decide(stay_online=True, **{flag: value}).online
        assert not decide(**{flag: value}).online


def test_staying_online_still_needs_a_connection_and_no_away_or_shutdown():
    assert not decide(stay_online=True, connected=False).online
    assert not decide(stay_online=True, shutdown=True).online
    assert not decide(stay_online=True, away=True).online


def test_away_uses_the_system_idle_time():
    kw = dict(enabled=True, minutes=2, busy=False, winzapp_away=False)
    assert not away_from_computer(idle_seconds=119, **kw)
    assert away_from_computer(idle_seconds=120, **kw)


def test_away_falls_back_to_winzapp_when_idle_is_unknown():
    kw = dict(enabled=True, minutes=2, busy=False, idle_seconds=None)
    assert away_from_computer(winzapp_away=True, **kw)
    assert not away_from_computer(winzapp_away=False, **kw)


def test_never_away_when_the_option_is_off_or_busy():
    kw = dict(minutes=2, idle_seconds=9999, winzapp_away=True)
    assert not away_from_computer(enabled=False, busy=False, **kw)
    assert not away_from_computer(enabled=True, busy=True, **kw)


def test_system_idle_is_unknown_off_windows(monkeypatch):
    monkeypatch.setattr(system_idle.sys, "platform", "linux")
    assert system_idle.system_idle_seconds() is None
