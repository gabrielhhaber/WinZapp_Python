"""Whole-number settings as native spin controls that correct themselves.

A number with a range is a ``wx.SpinCtrl``: Up/Down adjust it and typing
works as in any field. Typing never opens an error box. A value above the
maximum is cut to the maximum at once (``10000`` in a 1 to 1000 field becomes
``1000``); one below the minimum, an empty field or text that is not a number
is settled when the field loses focus, because "8" is a legitimate first
digit of "8080" in a field whose minimum is 1024. Issue #1170.
"""

import wx


# Ranges of the whole-number settings (issue #1170). The ceilings are far
# above any sensible value so no stored preference is cut on opening.
PORT_RANGE = (1024, 65535)
MEDIA_DAYS_RANGE = (0, 36500)       # 0 = unlimited
MEDIA_MB_RANGE = (0, 10_000_000)    # 0 = unlimited
BACKUP_HOURS_MAXIMUM = 100_000
PAGE_JUMP_MAXIMUM = 100_000


def parse_whole_number(text):
    """The whole number *text* holds, or None for empty, letters or a decimal."""
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return None


def clamp_to_range(number, minimum, maximum) -> int:
    return max(minimum, min(number, maximum))


def settle_text(text, minimum, maximum, fallback) -> int:
    """The value a field holding *text* settles on once the person is done
    typing: the number clamped to the range, or *fallback* (the last good
    value) when there is no number."""
    number = parse_whole_number(text)
    if number is None:
        return clamp_to_range(fallback, minimum, maximum)
    return clamp_to_range(number, minimum, maximum)


def exceeds_maximum(text, maximum) -> bool:
    """True while typing when *text* is a number already above *maximum*."""
    number = parse_whole_number(text)
    return number is not None and number > maximum


def _text(spin):
    return spin.GetTextValue() if hasattr(spin, "GetTextValue") else str(spin.GetValue())


def make_number_field(parent, minimum, maximum, initial=None, on_change=None):
    """A ``wx.SpinCtrl`` limited to [minimum, maximum] that clamps what is
    typed (see the module docstring)."""
    initial = minimum if initial is None else clamp_to_range(initial, minimum, maximum)
    spin = wx.SpinCtrl(parent, min=minimum, max=maximum, initial=initial)
    spin.winzapp_last_good = initial
    spin.Bind(wx.EVT_TEXT, lambda event: _on_text(spin, minimum, maximum, event))
    spin.Bind(wx.EVT_SPINCTRL, lambda event: _on_spin(spin, event))
    if on_change is not None:
        # Like the dialog's other spin controls: a SpinCtrl's own event does
        # not reach a dialog-level binding.
        spin.Bind(wx.EVT_SPINCTRL, on_change)
    spin.Bind(wx.EVT_KILL_FOCUS, lambda event: _on_kill_focus(spin, minimum, maximum, event))
    return spin


def read_number(spin, minimum, maximum) -> int:
    """The field's value for saving: always inside the range, whatever its
    text holds at this moment."""
    return settle_text(_text(spin),
                       minimum, maximum, getattr(spin, "winzapp_last_good", minimum))


def _on_text(spin, minimum, maximum, event):
    text = _text(spin)
    if exceeds_maximum(text, maximum):
        spin.SetValue(maximum)
        spin.winzapp_last_good = maximum
    else:
        number = parse_whole_number(text)
        if number is not None and minimum <= number <= maximum:
            spin.winzapp_last_good = number
    event.Skip()


def _on_spin(spin, event):
    spin.winzapp_last_good = spin.GetValue()
    event.Skip()


def _on_kill_focus(spin, minimum, maximum, event):
    value = read_number(spin, minimum, maximum)
    if spin.GetValue() != value or parse_whole_number(
            _text(spin)) != value:
        spin.SetValue(value)
    spin.winzapp_last_good = value
    event.Skip()
