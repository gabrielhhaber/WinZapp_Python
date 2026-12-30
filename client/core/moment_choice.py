"""Which of two equal local times a person means (the clocks went back).

Pure rules, no wx: the window is ui/dialogs/moment_choice_dialog.py. core/events.py
(moment_options) finds the moments a typed date and time can mean; when the
clock showed the time twice there are two, an hour (or half an hour) apart, and
nobody may be given one without knowing. Each is described by its local time and
its offset from UTC, so that the first and the second are told apart even when
a screen reader reads only the name of the choice."""

import datetime

FIRST_KEY = "time_first_occurrence"
SECOND_KEY = "time_second_occurrence"


def utc_offset_text(seconds, tz=None) -> str:
    """"UTC+02:00", "UTC-04:00", "UTC+05:30": the offset the clock had at *seconds*.
    *tz* is for tests: the zone of the machine when None."""
    moment = datetime.datetime.fromtimestamp(seconds, tz)
    if tz is None:
        moment = moment.astimezone()
    offset = moment.utcoffset()
    if offset is None:
        return "UTC"
    total = int(offset.total_seconds())
    sign = "+" if total >= 0 else "-"
    hours, rest = divmod(abs(total), 3600)
    return f"UTC{sign}{hours:02d}:{rest // 60:02d}"


def option_labels(options, time_text, t, tz=None) -> list:
    """One text per moment: "First occurrence, 02:30 (UTC+02:00)". *time_text* gives
    the local time of a moment as the window writes times."""
    keys = (FIRST_KEY, SECOND_KEY)
    return [t(keys[min(position, 1)]).format(time=time_text(seconds), offset=utc_offset_text(seconds, tz))
            for position, seconds in enumerate(options)]
