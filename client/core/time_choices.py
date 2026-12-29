"""The hours and minutes a person picks from when scheduling a message.

Pure rules, no wx: the lists the choice controls show and the conversion
between the 12-hour and the 24-hour reading of the same moment. The window is
ui/dialogs/schedule_dialog.py; the setting is user_interface.schedule_12_hour_time.
"""

SETTING = "schedule_12_hour_time"
AM, PM = "AM", "PM"


def uses_12_hour(settings) -> bool:
    """Whether the person asked for the 12-hour picker (off by default)."""
    section = (settings or {}).get("user_interface")
    return isinstance(section, dict) and section.get(SETTING) is True


def hour_choices(twelve: bool) -> list:
    """"00".."23", or "01".."12" in the 12-hour picker. Typing one digit reaches
    the number with a leading zero (7 reaches 07), see combo_search."""
    return [f"{h:02d}" for h in (range(1, 13) if twelve else range(24))]


def minute_choices() -> list:
    return [f"{m:02d}" for m in range(60)]


def meridiem_choices() -> list:
    return [AM, PM]


def to_12_hour(hour24: int):
    """(hour 1..12, "AM" or "PM") of an hour 0..23: 0 is 12 AM, 12 is 12 PM."""
    if not 0 <= hour24 <= 23:
        raise ValueError(hour24)
    return (hour24 % 12 or 12), (AM if hour24 < 12 else PM)


def to_24_hour(hour12: int, meridiem: str) -> int:
    """The hour 0..23 of "hour12 meridiem": 12 AM is 0, 12 PM is 12."""
    if not 1 <= hour12 <= 12 or meridiem not in (AM, PM):
        raise ValueError((hour12, meridiem))
    return hour12 % 12 + (12 if meridiem == PM else 0)


def selection_for(hour24: int, minute: int, twelve: bool):
    """(hour index, minute index, meridiem index or None) that show a moment."""
    if twelve:
        hour12, meridiem = to_12_hour(hour24)
        return hour12 - 1, minute, meridiem_choices().index(meridiem)
    return hour24, minute, None


def moment_from(hour_index: int, minute_index: int, meridiem_index, twelve: bool):
    """(hour 0..23, minute) of the chosen indexes, or None for a missing choice."""
    if hour_index < 0 or minute_index < 0 or (twelve and (meridiem_index is None or meridiem_index < 0)):
        return None
    if twelve:
        return to_24_hour(hour_index + 1, meridiem_choices()[meridiem_index]), minute_index
    return hour_index, minute_index
