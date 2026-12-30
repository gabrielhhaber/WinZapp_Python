"""The scheduled moment when the clocks change (daylight saving time).

No system setting is touched and no zone data is needed: a zone here is a small
tzinfo that follows the rules of the European Union (Europe/Sarajevo) or of the
United States. Where the clock skips an hour no time can be scheduled in it, so
a message can never go out an hour away from the time the person chose; where
the clock shows an hour twice, the first one is meant. An edited message left as
it was keeps its own moment."""

import datetime
from types import SimpleNamespace as NS

import pytest

from core import events
from core import scheduled_messages as sm
from core import time_choices as tc

UTC = datetime.timezone.utc
FMT = "%d.%m.%Y"


def _nth_weekday(year, month, weekday, n):
    """The day of month of the n-th *weekday* (Monday 0), or the last one when n is -1."""
    if n > 0:
        first = datetime.date(year, month, 1)
        return 1 + (weekday - first.weekday()) % 7 + 7 * (n - 1)
    last = (datetime.date(year + (month == 12), month % 12 + 1, 1) - datetime.timedelta(days=1))
    return last.day - (last.weekday() - weekday) % 7


class _Zone(datetime.tzinfo):
    """Standard time and daylight time, switching on given UTC moments of each year."""

    def __init__(self, standard, daylight, begins, ends):
        self.standard, self.daylight = datetime.timedelta(hours=standard), datetime.timedelta(hours=daylight)
        self._begins, self._ends = begins, ends

    def _is_daylight_utc(self, utc):
        year = utc.year
        return self._begins(year) <= utc.replace(tzinfo=UTC) < self._ends(year)

    def fromutc(self, moment):
        utc = moment.replace(tzinfo=None)
        offset = self.daylight if self._is_daylight_utc(utc) else self.standard
        local = (utc + offset).replace(tzinfo=self)
        # the second time the wall clock shows a time (the repeated hour) is fold=1, as zoneinfo does
        return local if local.utcoffset() == offset else local.replace(fold=1)

    def utcoffset(self, moment):
        """By the wall clock, as Python reads it: a time inside the skipped hour is read with
        the offset from before it, one inside the repeated hour with the first offset (fold=0)
        or the second (fold=1)."""
        wall = moment.replace(tzinfo=None)
        gap = self.daylight - self.standard
        begins = (self._begins(wall.year) + self.standard).replace(tzinfo=None)     # the wall time it jumps from
        repeated_from = (self._ends(wall.year) + self.daylight).replace(tzinfo=None) - gap
        if wall < begins + gap:
            return self.standard
        if wall < repeated_from:
            return self.daylight
        if wall < repeated_from + gap:
            return self.standard if moment.fold else self.daylight
        return self.standard

    def dst(self, moment):
        return self.utcoffset(moment) - self.standard

    def tzname(self, moment):
        return "x"


SARAJEVO = _Zone(1, 2, lambda y: datetime.datetime(y, 3, _nth_weekday(y, 3, 6, -1), 1, tzinfo=UTC),
                 lambda y: datetime.datetime(y, 10, _nth_weekday(y, 10, 6, -1), 1, tzinfo=UTC))
# United States, New York: 2:00 local standard on the second Sunday of March, 2:00 local daylight on the first of November.
NEW_YORK = _Zone(-5, -4, lambda y: datetime.datetime(y, 3, _nth_weekday(y, 3, 6, 2), 7, tzinfo=UTC),
                 lambda y: datetime.datetime(y, 11, _nth_weekday(y, 11, 6, 1), 6, tzinfo=UTC))


# A shift of half an hour (as on Lord Howe Island): 02:00 to 02:30 is skipped, 01:30 to 02:00 is shown twice.
HALF_HOUR = _Zone(10.5, 11, lambda y: datetime.datetime(y, 3, _nth_weekday(y, 3, 6, -1), 2, tzinfo=UTC) - datetime.timedelta(hours=10.5),
                  lambda y: datetime.datetime(y, 10, _nth_weekday(y, 10, 6, -1), 2, tzinfo=UTC) - datetime.timedelta(hours=11))
NO_CHANGE = [datetime.timezone.utc, datetime.timezone(datetime.timedelta(hours=5, minutes=30)),    # India
             datetime.timezone(datetime.timedelta(hours=9))]                                       # Japan


def _utc(seconds):
    return datetime.datetime.fromtimestamp(seconds, UTC).replace(tzinfo=None)


def _at(date, hour, minute, tz):
    options = sm.when_options(date, FMT, (hour, minute), tz)
    return options[0] if options else None


def test_the_zone_follows_the_rules_it_stands_for():
    assert SARAJEVO.utcoffset(datetime.datetime(2027, 3, 28, 1, 59)) == datetime.timedelta(hours=1)
    assert SARAJEVO.utcoffset(datetime.datetime(2027, 3, 28, 3, 0)) == datetime.timedelta(hours=2)
    assert SARAJEVO.utcoffset(datetime.datetime(2027, 10, 31, 1, 59)) == datetime.timedelta(hours=2)
    assert SARAJEVO.utcoffset(datetime.datetime(2027, 10, 31, 2, 30)) == datetime.timedelta(hours=2)
    assert SARAJEVO.utcoffset(datetime.datetime(2027, 10, 31, 2, 30, fold=1)) == datetime.timedelta(hours=1)
    assert SARAJEVO.utcoffset(datetime.datetime(2027, 10, 31, 3, 0)) == datetime.timedelta(hours=1)


@pytest.mark.parametrize("hour,minute", [(2, 0), (2, 1), (2, 30), (2, 59)])
def test_a_time_the_clock_skips_cannot_be_scheduled_in_sarajevo(hour, minute):
    assert _at("28.03.2027", hour, minute, SARAJEVO) is None


@pytest.mark.parametrize("hour,minute,utc", [(1, 59, (28, 0, 59)), (3, 0, (28, 1, 0)), (3, 30, (28, 1, 30))])
def test_the_times_around_the_skipped_hour_are_the_ones_chosen(hour, minute, utc):
    day, h, m = utc
    assert _utc(_at("28.03.2027", hour, minute, SARAJEVO)) == datetime.datetime(2027, 3, day, h, m)


def test_the_same_time_the_day_before_and_after_is_not_refused():
    for date in ("27.03.2027", "29.03.2027"):
        assert _at(date, 2, 30, SARAJEVO) is not None


@pytest.mark.parametrize("hour,minute", [(2, 0), (2, 30), (2, 59)])
def test_a_time_the_clock_shows_twice_is_the_first_one_in_sarajevo(hour, minute):
    seconds = _at("31.10.2027", hour, minute, SARAJEVO)
    assert _utc(seconds) == datetime.datetime(2027, 10, 31, 0, minute)     # 02:xx CEST = 00:xx UTC
    # and it reads back as the time chosen
    assert datetime.datetime.fromtimestamp(seconds, SARAJEVO).strftime("%H:%M") == f"{hour:02d}:{minute:02d}"


def test_the_hours_before_and_after_the_repeated_one_are_single():
    assert _utc(_at("31.10.2027", 1, 59, SARAJEVO)) == datetime.datetime(2027, 10, 30, 23, 59)
    assert _utc(_at("31.10.2027", 3, 0, SARAJEVO)) == datetime.datetime(2027, 10, 31, 2, 0)


def test_new_york_skips_2_30_in_march_and_repeats_1_30_in_november():
    assert _at("14.03.2027", 2, 30, NEW_YORK) is None
    assert _utc(_at("14.03.2027", 3, 0, NEW_YORK)) == datetime.datetime(2027, 3, 14, 7, 0)
    assert _utc(_at("07.11.2027", 1, 30, NEW_YORK)) == datetime.datetime(2027, 11, 7, 5, 30)    # the first, EDT


@pytest.mark.parametrize("twelve", [False, True])
def test_both_pickers_refuse_the_skipped_time_and_agree_on_the_repeated_one(twelve):
    def picked(hour, minute):
        return tc.moment_from(*tc.selection_for(hour, minute, twelve), twelve)
    assert _at("28.03.2027", *picked(2, 30), SARAJEVO) is None
    assert _at("31.10.2027", *picked(2, 30), SARAJEVO) == _at("31.10.2027", 2, 30, SARAJEVO)


def test_the_text_path_of_events_refuses_the_skipped_time_too():
    assert events.moment_options("28.03.2027", "02:30", FMT, "%H:%M", SARAJEVO) == []
    assert events.time_skipped("28.03.2027", "02:30", FMT, "%H:%M", SARAJEVO)


def test_a_time_shown_twice_has_two_moments_an_hour_apart_and_a_normal_one_has_one():
    first, second = sm.when_options("31.10.2027", FMT, (2, 30), SARAJEVO)
    assert second - first == 3600
    assert len(sm.when_options("31.10.2027", FMT, (3, 0), SARAJEVO)) == 1
    assert sm.when_options("28.03.2027", FMT, (2, 30), SARAJEVO) == []
    assert sm.when_options("31.02.2027", FMT, (2, 30), SARAJEVO) == []         # no such day
    assert sm.when_options("31.10.2027", FMT, None, SARAJEVO) == []


def test_new_york_has_two_moments_for_1_30_in_november():
    first, second = sm.when_options("07.11.2027", FMT, (1, 30), NEW_YORK)
    assert second - first == 3600 and _utc(first) == datetime.datetime(2027, 11, 7, 5, 30)


@pytest.mark.parametrize("minute", [0, 15, 29])
def test_a_shift_of_half_an_hour_skips_half_an_hour(minute):
    assert _at("28.03.2027", 2, minute, HALF_HOUR) is None
    assert _at("28.03.2027", 2, 30, HALF_HOUR) is not None


@pytest.mark.parametrize("minute,count", [(29, 1), (30, 2), (45, 2), (59, 2)])
def test_a_shift_of_half_an_hour_shows_half_an_hour_twice(minute, count):
    options = sm.when_options("31.10.2027", FMT, (1, minute), HALF_HOUR)
    assert len(options) == count
    if count == 2:
        assert options[1] - options[0] == 1800
    assert len(sm.when_options("31.10.2027", FMT, (2, 0), HALF_HOUR)) == 1


@pytest.mark.parametrize("zone", NO_CHANGE)
def test_a_zone_without_a_change_of_the_clock_never_skips_or_repeats_a_time(zone):
    for date in ("28.03.2027", "31.10.2027", "07.11.2027", "14.03.2027"):
        for hour in range(24):
            for minute in (0, 30, 59):
                assert len(sm.when_options(date, FMT, (hour, minute), zone)) == 1


# ------------------------------------------------- the offsets and the choice (core/moment_choice.py)

@pytest.mark.parametrize("zone,date,hour,minute,want", [
    (SARAJEVO, "28.03.2027", 4, 0, "UTC+02:00"), (SARAJEVO, "20.01.2027", 4, 0, "UTC+01:00"),
    (NEW_YORK, "10.07.2027", 4, 0, "UTC-04:00"), (NEW_YORK, "10.01.2027", 4, 0, "UTC-05:00"),
    (HALF_HOUR, "10.01.2027", 4, 0, "UTC+10:30"), (HALF_HOUR, "10.07.2027", 4, 0, "UTC+11:00"),
    (NO_CHANGE[1], "10.07.2027", 4, 0, "UTC+05:30"), (NO_CHANGE[0], "10.07.2027", 4, 0, "UTC+00:00")])
def test_the_offset_is_the_one_the_clock_had_at_that_moment(zone, date, hour, minute, want):
    from core import moment_choice as mc
    assert mc.utc_offset_text(_at(date, hour, minute, zone), zone) == want


def test_the_two_occurrences_are_told_apart_by_name_local_time_and_offset():
    from core import moment_choice as mc
    first, second = sm.when_options("31.10.2027", FMT, (2, 30), SARAJEVO)
    labels = mc.option_labels([first, second], lambda s: datetime.datetime.fromtimestamp(s, SARAJEVO).strftime("%H:%M"),
                              _I18n().t, SARAJEVO)
    assert labels == ["First occurrence, 02:30 (UTC+02:00)", "Second occurrence, 02:30 (UTC+01:00)"]


def test_the_two_occurrences_in_a_zone_that_moves_by_half_an_hour():
    from core import moment_choice as mc
    first, second = sm.when_options("31.10.2027", FMT, (1, 45), HALF_HOUR)
    labels = mc.option_labels([first, second], lambda s: datetime.datetime.fromtimestamp(s, HALF_HOUR).strftime("%H:%M"),
                              _I18n().t, HALF_HOUR)
    assert labels == ["First occurrence, 01:45 (UTC+11:00)", "Second occurrence, 01:45 (UTC+10:30)"]


def test_only_the_moments_still_allowed_are_offered(monkeypatch):
    mcd, asked = _chooser(monkeypatch, 0)
    assert mcd.pick_moment(None, _I18n(), "t", [1, 2], str, usable=lambda s: s > 1) == 2 and not asked
    assert mcd.pick_moment(None, _I18n(), "t", [1, 2], str) == 1 and len(asked) == 1


def _chooser(monkeypatch, answer):
    """pick_moment with a window that records what it was asked and answers *answer*
    (0 the first, 1 the second, None cancel)."""
    import ui.dialogs.moment_choice_dialog as mcd
    asked = []

    class Window:
        def __init__(self, parent, i18n, title, options, time_text):
            asked.append((title, list(options), mcd.mc.option_labels(options, time_text, i18n.t, SARAJEVO)))
            self.moment = None if answer is None else options[answer]

        def ShowModal(self):
            return mcd.wx.ID_OK if self.moment is not None else mcd.wx.ID_CANCEL

        def Destroy(self):
            pass
    monkeypatch.setattr(mcd, "MomentChoiceDialog", Window)
    return mcd, asked


def test_one_usable_moment_is_used_without_asking_and_none_leaves_the_first(monkeypatch):
    mcd, asked = _chooser(monkeypatch, 1)
    assert mcd.pick_moment(None, _I18n(), "t", [10, 20], str, usable=lambda s: s == 20) == 20
    assert mcd.pick_moment(None, _I18n(), "t", [10, 20], str, usable=lambda s: False) == 10
    assert mcd.pick_moment(None, _I18n(), "t", [10], str) == 10
    assert mcd.pick_moment(None, _I18n(), "t", [], str) is None
    assert asked == []


def test_two_usable_moments_are_asked_and_cancel_gives_none(monkeypatch):
    mcd, asked = _chooser(monkeypatch, 1)
    assert mcd.pick_moment(None, _I18n(), "t", [10, 20], str) == 20 and len(asked) == 1
    mcd, asked = _chooser(monkeypatch, None)
    assert mcd.pick_moment(None, _I18n(), "t", [10, 20], str) is None


# ---------------------------------------------------------------- the schedule window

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


TEXTS = {"time_first_occurrence": "First occurrence, {time} ({offset})",
         "time_second_occurrence": "Second occurrence, {time} ({offset})"}


class _I18n:
    def t(self, key):
        return TEXTS.get(key, key)


def _dialog(monkeypatch, date, hour_i, minute_i, kept=None, zone=SARAJEVO, now=(2027, 3, 20), answer=0):
    """The schedule window's OK on a stub; *answer* is what the person picks when two equal
    times are offered (0 the first, 1 the second, None cancels). Returns the stub, the
    handler, the messages shown and the questions asked."""
    import ui.dialogs.schedule_dialog as sd

    shown = []
    monkeypatch.setattr(sd.wx, "MessageBox", lambda message, *a, **k: shown.append(message))
    monkeypatch.setattr(sd.time, "time", lambda: datetime.datetime(*now, 12, tzinfo=UTC).timestamp())
    # Every question about the moment is answered in *zone*, never in the machine's own.
    real = events.moment_options
    for module in (events, sm):
        monkeypatch.setattr(module, "moment_options", lambda d, t, df, tf, tz=None: real(d, t, df, tf, zone))
    _, asked = _chooser(monkeypatch, answer)
    stub = NS(_mw=NS(i18n=_I18n()), _twelve=False, _date_fmt=FMT, _choosing=False, _kept=kept,
              _hour=_Choice(hour_i), _minute=_Choice(minute_i), _meridiem=None,
              _date=_Field(date), _text=_Field("hello"), attachment="", text="", when=0,
              _picked=lambda: (date, hour_i, minute_i, None),
              _time_text=lambda s: datetime.datetime.fromtimestamp(s, zone).strftime("%H:%M"))
    stub.EndModal = lambda code: setattr(stub, "ended", code)
    return stub, sd.ScheduleMessageDialog._on_ok, shown, asked


def test_a_time_that_does_not_exist_is_said_so_and_the_date_is_not_blamed(monkeypatch):
    dialog, ok, shown, asked = _dialog(monkeypatch, "28.03.2027", 2, 30)
    ok(dialog)
    assert dialog.when == 0 and not hasattr(dialog, "ended") and shown == ["time_skipped"] and not asked


def test_a_date_that_does_not_exist_is_still_a_date_problem(monkeypatch):
    dialog, ok, shown, _ = _dialog(monkeypatch, "31.02.2027", 2, 30)
    ok(dialog)
    assert dialog.when == 0 and shown == ["schedule_date_invalid"]


def test_the_dialog_schedules_the_neighbouring_time_it_was_asked_for(monkeypatch):
    dialog, ok, shown, asked = _dialog(monkeypatch, "28.03.2027", 3, 0)
    ok(dialog)
    assert _utc(dialog.when) == datetime.datetime(2027, 3, 28, 1, 0) and not shown and not asked


def test_an_ordinary_time_asks_nothing(monkeypatch):
    dialog, ok, shown, asked = _dialog(monkeypatch, "30.10.2027", 14, 15, now=(2027, 10, 28))
    ok(dialog)
    assert dialog.when and not shown and not asked


def test_a_time_shown_twice_asks_with_both_moments_described(monkeypatch):
    dialog, ok, shown, asked = _dialog(monkeypatch, "31.10.2027", 2, 30, now=(2027, 10, 28), answer=0)
    ok(dialog)
    (title, options, labels), = asked
    assert labels == ["First occurrence, 02:30 (UTC+02:00)", "Second occurrence, 02:30 (UTC+01:00)"]
    assert _utc(dialog.when) == datetime.datetime(2027, 10, 31, 0, 30) and not shown


def test_the_second_occurrence_can_be_chosen(monkeypatch):
    dialog, ok, shown, asked = _dialog(monkeypatch, "31.10.2027", 2, 30, now=(2027, 10, 28), answer=1)
    ok(dialog)
    assert _utc(dialog.when) == datetime.datetime(2027, 10, 31, 1, 30)


def test_cancelling_the_question_schedules_nothing_and_keeps_the_window(monkeypatch):
    dialog, ok, shown, asked = _dialog(monkeypatch, "31.10.2027", 2, 30, now=(2027, 10, 28), answer=None)
    ok(dialog)
    assert dialog.when == 0 and not hasattr(dialog, "ended") and asked


def test_when_the_first_of_two_equal_times_is_too_soon_the_second_is_taken_without_asking(monkeypatch):
    # now is 00:25 UTC on 31 October: the first 02:30 (00:30 UTC) is 5 minutes away, the minimum is 10
    dialog, ok, shown, asked = _dialog(monkeypatch, "31.10.2027", 2, 30, now=(2027, 10, 31))
    import ui.dialogs.schedule_dialog as sd
    monkeypatch.setattr(sd.time, "time", lambda: datetime.datetime(2027, 10, 31, 0, 25, tzinfo=UTC).timestamp())
    ok(dialog)
    assert _utc(dialog.when) == datetime.datetime(2027, 10, 31, 1, 30) and not shown and not asked


def test_an_edited_message_left_as_it_was_keeps_its_own_moment_and_asks_nothing(monkeypatch):
    # the second 02:30 of 31 October, with 17 seconds: re-reading would give the first one, on the minute
    second = int(datetime.datetime(2027, 10, 31, 1, 30, 17, tzinfo=UTC).timestamp())
    kept = (second, ("31.10.2027", 2, 30, None))
    dialog, ok, shown, asked = _dialog(monkeypatch, "31.10.2027", 2, 30, kept=kept, now=(2027, 10, 28))
    ok(dialog)
    assert dialog.when == second and not shown and not asked


def test_an_edited_message_whose_time_was_changed_is_read_anew(monkeypatch):
    second = int(datetime.datetime(2027, 10, 31, 1, 30, 17, tzinfo=UTC).timestamp())
    for date, hi, mi, want in (("31.10.2027", 2, 31, datetime.datetime(2027, 10, 31, 0, 31)),
                               ("31.10.2027", 3, 30, datetime.datetime(2027, 10, 31, 2, 30)),
                               ("30.10.2027", 2, 30, datetime.datetime(2027, 10, 30, 0, 30))):
        kept = (second, ("31.10.2027", 2, 30, None))
        dialog, ok, _, _ = _dialog(monkeypatch, date, hi, mi, kept=kept, now=(2027, 10, 28), answer=0)
        ok(dialog)
        assert _utc(dialog.when) == want and dialog.when != second


def test_an_edited_message_left_as_it_was_but_now_too_close_is_still_refused(monkeypatch):
    soon = int(datetime.datetime(2027, 3, 20, 12, 0, 5, tzinfo=UTC).timestamp())
    kept = (soon, ("20.03.2027", 13, 0, None))
    dialog, ok, shown, _ = _dialog(monkeypatch, "20.03.2027", 13, 0, kept=kept)
    ok(dialog)
    assert dialog.when == 0 and shown


# ---------------------------------------------------------------- the event window, the same rules

def _event(monkeypatch, start, end=("", ""), answer=0, kept=None):
    import ui.dialogs.event_dialog as ed

    shown = []
    monkeypatch.setattr(ed.wx, "MessageBox", lambda message, *a, **k: shown.append(message))
    monkeypatch.setattr(ed.time, "time", lambda: datetime.datetime(2027, 3, 1, 12, tzinfo=UTC).timestamp())
    real = ed.ev.moment_options
    monkeypatch.setattr(ed.ev, "moment_options", lambda d, t, df, tf, tz=None: real(d, t, df, tf, SARAJEVO))
    _, asked = _chooser(monkeypatch, answer)
    stub = NS(_mw=NS(i18n=_I18n()), _formats=(FMT, "%H:%M"), _event={}, _call=NS(GetSelection=lambda: 0),
              _guests=NS(GetValue=lambda: False), _name=_Field("n"), _description=_Field(""), _location=_Field(""),
              _start_date=_Field(start[0]), _start_time=_Field(start[1]),
              _end_date=_Field(end[0]), _end_time=_Field(end[1]),
              _time_text=lambda s: datetime.datetime.fromtimestamp(s, SARAJEVO).strftime("%H:%M"))
    stub._not_a_moment = lambda d, t: ed.EventDialog._not_a_moment(stub, d, t)
    stub._kept = kept or {}
    stub._options_of = lambda which, d, t: ed.EventDialog._options_of(stub, which, d, t)
    stub.EndModal = lambda code: setattr(stub, "ended", code)
    return stub, ed.EventDialog._on_ok, shown, asked


def test_an_event_at_a_time_that_does_not_exist_says_so(monkeypatch):
    dialog, ok, shown, _ = _event(monkeypatch, ("28.03.2027", "02:30"))
    ok(dialog)
    assert shown == ["time_skipped"] and not hasattr(dialog, "ended")


def test_an_event_with_an_unreadable_time_is_still_an_invalid_date(monkeypatch):
    dialog, ok, shown, _ = _event(monkeypatch, ("28.03.2027", "25:99"))
    ok(dialog)
    assert shown == ["event_date_invalid"]


def test_an_event_at_a_time_shown_twice_asks_which(monkeypatch):
    dialog, ok, shown, asked = _event(monkeypatch, ("31.10.2027", "02:30"), answer=1)
    ok(dialog)
    assert len(asked) == 1 and _utc(dialog.fields["startTime"]) == datetime.datetime(2027, 10, 31, 1, 30)


def test_an_event_ending_before_it_starts_after_the_choice_is_refused(monkeypatch):
    dialog, ok, shown, asked = _event(monkeypatch, ("31.10.2027", "03:30"), end=("31.10.2027", "02:30"), answer=1)
    ok(dialog)
    assert shown == ["event_end_before_start"] and not hasattr(dialog, "ended")


def test_the_end_choice_offers_only_moments_not_before_the_start_chosen(monkeypatch):
    # both times are ambiguous: the second start (01:30 UTC) leaves only the second end, taken without a second question
    dialog, ok, shown, asked = _event(monkeypatch, ("31.10.2027", "02:30"), end=("31.10.2027", "02:45"), answer=1)
    ok(dialog)
    assert len(asked) == 1 and not shown
    assert _utc(dialog.fields["startTime"]) == datetime.datetime(2027, 10, 31, 1, 30)
    assert _utc(dialog.fields["endTime"]) == datetime.datetime(2027, 10, 31, 1, 45)


def _kept_event(second, shown):
    return {"start": (second, shown), "end": (second + 900, ("31.10.2027", "02:45"))}


def test_an_event_edited_without_touching_its_time_keeps_both_moments_and_asks_nothing(monkeypatch):
    start = int(datetime.datetime(2027, 10, 31, 1, 30, 17, tzinfo=UTC).timestamp())     # the second 02:30, 17 seconds in
    kept = _kept_event(start, ("31.10.2027", "02:30"))
    dialog, ok, shown, asked = _event(monkeypatch, ("31.10.2027", "02:30"), end=("31.10.2027", "02:45"), kept=kept)
    ok(dialog)
    assert not asked and not shown
    assert dialog.fields["startTime"] == start and dialog.fields["endTime"] == start + 900


def test_an_event_whose_time_was_changed_is_read_anew_and_asked(monkeypatch):
    start = int(datetime.datetime(2027, 10, 31, 1, 30, 17, tzinfo=UTC).timestamp())
    kept = _kept_event(start, ("31.10.2027", "02:30"))
    dialog, ok, shown, asked = _event(monkeypatch, ("31.10.2027", "02:40"), end=("31.10.2027", "02:45"), kept=kept, answer=0)
    ok(dialog)
    assert len(asked) == 1 and _utc(dialog.fields["startTime"]) == datetime.datetime(2027, 10, 31, 0, 40)


def test_an_event_whose_date_was_changed_is_validated_again(monkeypatch):
    start = int(datetime.datetime(2027, 10, 31, 1, 30, 17, tzinfo=UTC).timestamp())
    kept = _kept_event(start, ("31.10.2027", "02:30"))
    dialog, ok, shown, asked = _event(monkeypatch, ("28.03.2027", "02:30"), kept=kept)
    ok(dialog)
    assert shown == ["time_skipped"] and not hasattr(dialog, "ended")


def test_an_event_without_an_end_keeps_having_none_when_edited(monkeypatch):
    start = int(datetime.datetime(2027, 10, 31, 1, 30, 17, tzinfo=UTC).timestamp())
    dialog, ok, shown, asked = _event(monkeypatch, ("31.10.2027", "02:30"), kept={"start": (start, ("31.10.2027", "02:30"))})
    ok(dialog)
    assert dialog.fields["startTime"] == start and dialog.fields["endTime"] is None and not asked


def test_an_event_in_the_repeated_hour_ending_earlier_on_the_clock_is_not_refused_before_the_choice(monkeypatch):
    # start 02:45 (first or second), end 02:30 (first or second): only the first 02:45 and the second
    # 02:30 are in order, so there is nothing to ask and no choice that would be refused afterwards
    dialog, ok, shown, asked = _event(monkeypatch, ("31.10.2027", "02:45"), end=("31.10.2027", "02:30"), answer=1)
    ok(dialog)
    assert not shown and not asked
    assert _utc(dialog.fields["startTime"]) == datetime.datetime(2027, 10, 31, 0, 45)
    assert _utc(dialog.fields["endTime"]) == datetime.datetime(2027, 10, 31, 1, 30)


def test_the_event_question_says_which_of_the_two_times_it_asks_about(monkeypatch):
    monkeypatch.setitem(TEXTS, "event_start_time_label", "Start &time:")
    monkeypatch.setitem(TEXTS, "event_end_time_label", "End t&ime (optional):")
    dialog, ok, shown, asked = _event(monkeypatch, ("31.10.2027", "02:15"), end=("31.10.2027", "02:45"))
    ok(dialog)
    assert [title for title, _, _ in asked] == ["Start time", "End time (optional)"]


def test_a_question_left_open_until_the_time_is_too_close_schedules_nothing(monkeypatch):
    import ui.dialogs.schedule_dialog as sd

    dialog, ok, shown, asked = _dialog(monkeypatch, "31.10.2027", 2, 30, now=(2027, 10, 28))
    clock = [datetime.datetime(2027, 10, 28, 12, tzinfo=UTC).timestamp()]
    monkeypatch.setattr(sd.time, "time", lambda: clock[0])

    def answer_late(parent, i18n, title, options, time_text, usable=None):
        clock[0] = options[0]
        return options[0]

    monkeypatch.setattr(sd, "pick_moment", answer_late)
    ok(dialog)
    assert shown == ["schedule_error_window"] and not hasattr(dialog, "ended") and dialog.when == 0
