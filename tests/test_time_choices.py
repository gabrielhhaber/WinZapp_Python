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


H24, H12 = "%H:%M", "%I:%M %p"


def _settings(value):
    return {"user_interface": {tc.SETTING: value}}


@pytest.mark.parametrize("settings", [{}, None, {"user_interface": {}}, {"user_interface": None},
                                      _settings("app"), _settings(True), _settings(None)])
def test_the_clock_is_the_apps_until_one_is_chosen(settings):
    assert tc.uses_12_hour(settings, H24) is False
    assert tc.uses_12_hour(settings, H12) is True
    assert tc.time_format(settings, H24) == H24 and tc.time_format(settings, H12) == H12


@pytest.mark.parametrize("app_format", [H24, H12])
def test_a_chosen_clock_wins_and_times_are_written_in_it(app_format):
    assert tc.uses_12_hour(_settings("12"), app_format) is True
    assert tc.uses_12_hour(_settings("24"), app_format) is False
    assert tc.time_format(_settings("12"), app_format) == H12
    assert tc.time_format(_settings("24"), app_format) == H24


@pytest.mark.parametrize("settings", [{}, _settings("12")])
def test_a_12_hour_format_without_am_pm_still_tells_the_halves_of_the_day_apart(settings):
    assert tc.time_format(settings, "%I:%M") == H12
    assert tc.time_format(settings, "%I.%M %p") == "%I.%M %p"
    assert tc.time_format(_settings("24"), "%I:%M") == H24


def test_a_box_nobody_touched_keeps_following_the_app():
    settings = {}
    tc.store_choice(settings, True, True)
    assert settings == {} and tc.uses_12_hour(settings, H24) is False
    tc.store_choice(settings, True, False)
    assert tc.uses_12_hour(settings, H12) is False
    tc.store_choice(settings, False, True)
    assert tc.uses_12_hour(settings, H24) is True


def test_the_choice_travels_with_exported_settings():
    from core import settings_transfer as st
    from core.utils import DEFAULT_SETTINGS

    default = DEFAULT_SETTINGS["user_interface"][tc.SETTING]
    assert default == tc.APP
    assert all(st._same_kind(value, default) for value in (tc.APP, tc.TWELVE, tc.TWENTY_FOUR))


class _Choice:
    def __init__(self, index):
        self.index = index

    def GetSelection(self):
        return self.index

    def SetSelection(self, index):
        self.index = index

    def SetName(self, name):
        self.name = name

    def Bind(self, *_args):
        pass


class _Field:
    def __init__(self, value):
        self.value = value

    def GetValue(self):
        return self.value


class _I18n:
    def __init__(self, time_fmt="%H:%M"):
        self.time_fmt = time_fmt

    def t(self, key):
        return {"date_fmt": "%d.%m.%Y", "time_fmt": self.time_fmt,
                "schedule_date_invalid": "date like {date}"}.get(key, key)


def _dialog(twelve, hour_i, minute_i, meridiem_i, time_fmt="%H:%M"):
    from types import SimpleNamespace

    from ui.dialogs.schedule_dialog import ScheduleMessageDialog

    stub = SimpleNamespace(
        _mw=SimpleNamespace(i18n=_I18n(time_fmt), settings={}), _twelve=twelve, _choosing=False,
        _date_fmt="%d.%m.%Y",
        _hour=_Choice(hour_i), _minute=_Choice(minute_i),
        _meridiem=None if meridiem_i is None else _Choice(meridiem_i),
        _date=_Field((datetime.date.today() + datetime.timedelta(days=5)).strftime("%d.%m.%Y")),
        _text=_Field("hello"), attachment="", text="", when=0)
    stub.EndModal = lambda code: setattr(stub, "ended", code)
    return stub, ScheduleMessageDialog._on_ok


# "%I:%M" is what a Regional format may bring: a time written in it loses its half of the day.
@pytest.mark.parametrize("time_fmt", ["%H:%M", "%I:%M %p", "%I:%M"])
def test_the_same_moment_is_scheduled_from_either_picker(time_fmt):
    a, ok_a = _dialog(False, 13, 5, None, time_fmt)       # 13:05
    b, ok_b = _dialog(True, 0, 5, 1, time_fmt)            # 01:05 PM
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


def test_a_wrong_date_is_told_without_a_time_to_type(monkeypatch):
    import ui.dialogs.schedule_dialog as sd

    shown = []
    monkeypatch.setattr(sd.wx, "MessageBox", lambda *a, **k: shown.append(a[0]))
    d, ok = _dialog(False, 13, 5, None)
    d._date.value = "tomorrow"
    ok(d)
    assert d.when == 0
    assert shown == ["date like " + datetime.date.today().strftime("%d.%m.%Y")]


def test_the_clock_is_that_of_the_regional_format_and_not_of_the_language(monkeypatch):
    """Windows in 12 hours, WinZapp in a language of 24: every time is read with
    AM/PM, so it is picked with it, also where Windows leaves the AM/PM out."""
    from core import locale_format as lf

    for windows, twelve in (("%I:%M %p", True), ("%I:%M", True), ("%H.%M", False), (None, False)):
        monkeypatch.setattr(lf, "_windows_time_strftime", lambda windows=windows: windows)
        assert tc.uses_12_hour({}, lf.regional_pattern(_I18n("%H:%M").t, "time")) is twelve


def test_enter_that_only_closes_an_open_list_schedules_nothing():
    d, ok = _dialog(False, 13, 5, None)
    d._choosing = True
    ok(d)
    assert d.when == 0 and not hasattr(d, "ended")
    d._choosing = False
    ok(d)
    assert d.when


@pytest.mark.parametrize("key, dropped, choosing", [
    ("WXK_RETURN", True, True), ("WXK_NUMPAD_ENTER", True, True),
    ("WXK_RETURN", False, False), ("WXK_TAB", True, False)])
def test_enter_is_held_only_while_a_list_is_open(monkeypatch, key, dropped, choosing):
    from types import SimpleNamespace

    import ui.dialogs.schedule_dialog as sd

    later = []
    monkeypatch.setattr(sd.wx, "CallAfter", later.append)
    skipped = []
    event = SimpleNamespace(GetKeyCode=lambda: getattr(sd.wx, key), Skip=lambda: skipped.append(1),
                            GetEventObject=lambda: SimpleNamespace(is_dropped_down=lambda: dropped))
    stub = SimpleNamespace(_choosing=False)
    stub._chosen = lambda: sd.ScheduleMessageDialog._chosen(stub)
    sd.ScheduleMessageDialog._on_list_key(stub, event)
    assert skipped and stub._choosing is choosing
    for call in later:
        call()
    assert stub._choosing is False


def _built(monkeypatch, twelve, when):
    """The lists _build_time() makes, as (label, rows) in Tab order, and the window."""
    from types import SimpleNamespace

    import ui.dialogs.schedule_dialog as sd

    made, labels = [], []
    monkeypatch.setattr(sd.wx, "StaticText", lambda _p, label: labels.append(label))

    def choice(_panel, choices):
        made.append((labels[-1], choices))
        return _Choice(-1)
    monkeypatch.setattr(sd, "TypeAheadChoice", choice)
    stub, _ok = _dialog(twelve, 0, 0, None)
    stub._on_list_key = None
    stub._pick_list = lambda *a: sd.ScheduleMessageDialog._pick_list(stub, *a)
    sizer = SimpleNamespace(Add=lambda *a: None)
    stub._hour, stub._minute, stub._meridiem = sd.ScheduleMessageDialog._build_time(
        stub, None, sizer, when)
    return stub, made


@pytest.mark.parametrize("twelve", [False, True])
@pytest.mark.parametrize("hour, minute", [(0, 0), (9, 7), (12, 0), (13, 5), (23, 59)])
def test_a_scheduled_time_left_untouched_is_scheduled_again_as_it_was(monkeypatch, twelve, hour, minute):
    from ui.dialogs.schedule_dialog import ScheduleMessageDialog

    day = datetime.date.today() + datetime.timedelta(days=5)
    when = int(datetime.datetime.combine(day, datetime.time(hour, minute)).timestamp())
    stub, _made = _built(monkeypatch, twelve, when)
    ScheduleMessageDialog._on_ok(stub)
    assert stub.when == when


def test_am_pm_is_a_list_only_with_the_12_hour_clock(monkeypatch):
    when = datetime.datetime(2030, 5, 1, 13, 5).timestamp()
    _stub, made = _built(monkeypatch, True, when)
    assert [label for label, _rows in made] == [
        "schedule_hour_label", "schedule_minute_label", "schedule_meridiem_label"]
    assert len(made[0][1]) == 12
    stub, made = _built(monkeypatch, False, when)
    assert [label for label, _rows in made] == ["schedule_hour_label", "schedule_minute_label"]
    assert stub._meridiem is None and len(made[0][1]) == 24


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


def test_the_digits_of_an_arabic_keyboard_reach_the_same_rows():
    assert _typed(tc.hour_choices(False), "\u0661\u0667") == "17"
    assert _typed(tc.minute_choices(), "\u0665") == "05"


def test_a_number_the_list_does_not_have_falls_back_to_the_last_digit():
    """24 is not an hour: the 4 is taken as 04, as a single key."""
    assert _typed(tc.hour_choices(False), "24") == "04"


def test_the_am_pm_list_keeps_the_letter_search():
    assert _typed(tc.meridiem_choices(), "p") == "PM"
