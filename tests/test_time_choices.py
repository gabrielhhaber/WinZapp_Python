"""The hour, minute and AM/PM choices of the scheduling window."""

import datetime

import pytest

from core import time_choices as tc


def test_the_24_hour_lists():
    assert tc.hour_choices(False)[0] == "00" and tc.hour_choices(False)[-1] == "23"
    assert len(tc.hour_choices(False)) == 24
    assert tc.minute_choices()[0] == "00" and tc.minute_choices()[-1] == "59"
    assert len(tc.minute_choices()) == 60


def test_the_12_hour_list_runs_from_01_to_12():
    assert tc.hour_choices(True) == [f"{h:02d}" for h in range(1, 13)]
    assert tc.meridiem_choices() == ["AM", "PM"]


@pytest.mark.parametrize("h24, h12, m", [
    (0, 12, "AM"), (1, 1, "AM"), (11, 11, "AM"), (12, 12, "PM"),
    (13, 1, "PM"), (23, 11, "PM")])
def test_the_two_readings_of_the_same_hour(h24, h12, m):
    assert tc.to_12_hour(h24) == (h12, m)
    assert tc.to_24_hour(h12, m) == h24


@pytest.mark.parametrize("h24", range(24))
@pytest.mark.parametrize("minute", [0, 1, 59])
def test_every_moment_survives_the_round_trip(h24, minute):
    for twelve in (False, True):
        hi, mi, pi = tc.selection_for(h24, minute, twelve)
        assert tc.moment_from(hi, mi, pi, twelve) == (h24, minute)


def test_a_missing_choice_is_not_a_moment():
    assert tc.moment_from(-1, 0, None, False) is None
    assert tc.moment_from(3, -1, None, False) is None
    assert tc.moment_from(3, 0, None, True) is None
    assert tc.moment_from(3, 0, -1, True) is None


@pytest.mark.parametrize("bad", [(0, "AM"), (13, "PM"), (5, "xm")])
def test_an_impossible_12_hour_value_is_refused(bad):
    with pytest.raises(ValueError):
        tc.to_24_hour(*bad)


def test_the_12_hour_picker_is_off_unless_asked_for():
    assert tc.uses_12_hour({}) is False
    assert tc.uses_12_hour({"user_interface": {}}) is False
    assert tc.uses_12_hour({"user_interface": {"schedule_12_hour_time": "yes"}}) is False
    assert tc.uses_12_hour({"user_interface": {"schedule_12_hour_time": True}}) is True


def test_the_chosen_time_keeps_the_moment_the_window_was_opened_with():
    when = datetime.datetime(2026, 12, 30, 0, 0).timestamp()
    moment = datetime.datetime.fromtimestamp(when)
    hi, mi, pi = tc.selection_for(moment.hour, moment.minute, True)
    assert (tc.hour_choices(True)[hi], tc.minute_choices()[mi], tc.meridiem_choices()[pi]) == ("12", "00", "AM")


class _Choice:
    def __init__(self, index):
        self.index = index

    def GetSelection(self):
        return self.index


class _Field:
    def __init__(self, value):
        self.value = value

    def GetValue(self):
        return self.value


class _I18n:
    def t(self, key):
        return {"date_fmt": "%d.%m.%Y", "time_fmt": "%H:%M"}.get(key, key)


def _dialog(twelve, hour_i, minute_i, meridiem_i):
    from types import SimpleNamespace

    from ui.dialogs.schedule_dialog import ScheduleMessageDialog

    stub = SimpleNamespace(
        _mw=SimpleNamespace(i18n=_I18n()), _twelve=twelve,
        _hour=_Choice(hour_i), _minute=_Choice(minute_i),
        _meridiem=None if meridiem_i is None else _Choice(meridiem_i),
        _date=_Field((datetime.date.today() + datetime.timedelta(days=5)).strftime("%d.%m.%Y")),
        _text=_Field("hello"), attachment="", text="", when=0)
    stub.EndModal = lambda code: setattr(stub, "ended", code)
    return stub, ScheduleMessageDialog._on_ok


def test_the_same_moment_is_scheduled_from_either_picker():
    a, ok_a = _dialog(False, 13, 5, None)       # 13:05
    b, ok_b = _dialog(True, 0, 5, 1)            # 01:05 PM
    ok_a(a)
    ok_b(b)
    assert a.when == b.when != 0
    assert datetime.datetime.fromtimestamp(a.when).strftime("%H:%M") == "13:05"


def test_midnight_and_noon_in_the_12_hour_picker():
    for (hi, mi, pi), want in (((11, 0, 0), "00:00"), ((11, 0, 1), "12:00")):
        d, ok = _dialog(True, hi, mi, pi)
        ok(d)
        assert datetime.datetime.fromtimestamp(d.when).strftime("%H:%M") == want


def test_a_missing_choice_is_refused_and_nothing_is_scheduled(monkeypatch):
    import ui.dialogs.schedule_dialog as sd

    shown = []
    monkeypatch.setattr(sd.wx, "MessageBox", lambda *a, **k: shown.append(a[0]))
    d, ok = _dialog(False, -1, 5, None)
    ok(d)
    assert d.when == 0 and shown


def _typed(choices, keys, current=0):
    """What the list shows after the digits in *keys* are typed in a row."""
    from core.combo_search import search_step

    buffer = ""
    for key in keys:
        buffer += key
        idx, buffer = search_step(choices, current, buffer)
        if idx is not None:
            current = idx
    return choices[current]


@pytest.mark.parametrize("keys, shown", [
    ("7", "07"), ("07", "07"), ("1", "01"), ("10", "10"), ("11", "11"), ("12", "12"),
    ("17", "17"), ("2", "02"), ("20", "20"), ("23", "23"), ("0", "00"), ("00", "00"),
    ("9", "09"), ("19", "19"), ("21", "21")])
def test_hours_of_the_24_hour_list_by_typing(keys, shown):
    assert _typed(tc.hour_choices(False), keys) == shown


@pytest.mark.parametrize("keys, shown", [
    ("1", "01"), ("10", "10"), ("11", "11"), ("12", "12"), ("7", "07"), ("07", "07"), ("9", "09")])
def test_hours_of_the_12_hour_list_by_typing(keys, shown):
    assert _typed(tc.hour_choices(True), keys) == shown


@pytest.mark.parametrize("keys, shown", [
    ("5", "05"), ("05", "05"), ("50", "50"), ("59", "59"), ("0", "00"), ("00", "00"),
    ("30", "30"), ("1", "01"), ("15", "15"), ("45", "45")])
def test_minutes_by_typing(keys, shown):
    assert _typed(tc.minute_choices(), keys) == shown


def test_a_number_the_list_does_not_have_falls_back_to_the_last_digit():
    """24 is not an hour: the 4 is taken as 04, as a single key."""
    assert _typed(tc.hour_choices(False), "24") == "04"


def test_the_am_pm_list_keeps_the_letter_search():
    assert _typed(tc.meridiem_choices(), "p") == "PM"
