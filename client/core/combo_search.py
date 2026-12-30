"""Multi-letter type-ahead for wx lists and read-only combo boxes.

A Win32 LISTBOX and COMBOBOX restart the search on every keystroke: "B" then
"A" lands on the first "A" entry, not on "Ba". wx.ListCtrl (SysListView32) and
wx.TreeCtrl accumulate keystrokes natively and need nothing from this module.

The typed letter is consumed, so the native single-letter jump never happens:
the selection moves once, and the control's own selection event is sent once,
with the final row. Lists are built with the classes in
core/type_ahead_controls.py, which bind this on creation.
"""

import time
import wx

from core.utils import normalize_for_search

# Someone navigating by ear types a letter, waits for the announcement and only
# then types the next one; at 1.0s the second letter started a new search.
SEARCH_TIMEOUT_SECONDS = 2.5


def find_incremental_match(choices, prefix: str, start: int = 0):
    """Index of the first entry in *choices* starting with *prefix* (case and
    diacritics ignored), searching from *start* and wrapping around, or None."""
    needle = normalize_for_search(prefix, mode="nfkd") if prefix else ""
    if not needle:
        return None
    choices = list(choices)
    for step in range(len(choices)):
        idx = (start + step) % len(choices)
        if normalize_for_search(choices[idx], mode="nfkd").startswith(needle):
            return idx
    return None


def next_search_buffer(
    buffer: str, char: str, elapsed: float, timeout: float = SEARCH_TIMEOUT_SECONDS
) -> str:
    """*buffer* extended with *char* within *timeout*, else just *char*."""
    return (buffer + char) if elapsed <= timeout else char


def _two_digit_match(choices, buffer: str):
    """Index for a list of two-digit numbers ("00".."23", "00".."59"), or None
    when *choices* is not such a list or *buffer* is not digits.

    One digit selects the number written with a leading zero (7 reaches 07), two
    digits select exactly that number (10, 17, 07). So 1 reaches 01, and 1 then 0
    reaches 10; nothing waits after a key."""
    if not buffer.isdecimal() or len(buffer) > 2 or not choices:
        return None
    if not all(len(c) == 2 and c.isdigit() for c in choices):
        return None
    target = f"{int(buffer):02d}"      # int(): an Arabic keyboard types its own digits
    return choices.index(target) if target in choices else None


def search_step(choices, current: int, buffer: str):
    """(index to select or None, buffer to keep) after a keystroke.

    A longer prefix may stay on the current row. A single letter, or a sequence
    that stopped matching, moves to the next row starting with the last letter,
    so repeating a letter cycles through its rows."""
    padded = _two_digit_match(choices, buffer)
    if padded is not None:
        return padded, buffer
    if len(buffer) > 1:
        idx = find_incremental_match(choices, buffer, max(current, 0))
        if idx is not None:
            return idx, buffer
        buffer = buffer[-1]
        padded = _two_digit_match(choices, buffer)
        if padded is not None:
            return padded, buffer
    return find_incremental_match(choices, buffer, current + 1), buffer


def _typed_char(event) -> str:
    """The printable character of an EVT_CHAR, or "" for a key or shortcut."""
    # AltGr arrives as Ctrl+Alt and types letters such as the Polish ones.
    if event.ControlDown() != event.AltDown():
        return ""
    key = event.GetUnicodeKey()
    char = chr(key) if key != wx.WXK_NONE else ""
    return char if char.isprintable() else ""


def _is_multi_select(control) -> bool:
    return isinstance(control, wx.ListBox) and (
        control.HasFlag(wx.LB_EXTENDED) or control.HasFlag(wx.LB_MULTIPLE))


def _current_index(control) -> int:
    if _is_multi_select(control):
        selected = control.GetSelections()
        return selected[-1] if selected else wx.NOT_FOUND
    return control.GetSelection()


def _select(control, idx: int) -> None:
    """Move to *idx* and send the event a native jump would have sent."""
    if isinstance(control, wx.ListBox):
        event_type = wx.wxEVT_LISTBOX
        if _is_multi_select(control):
            for selected in control.GetSelections():
                control.Deselect(selected)
    elif isinstance(control, wx.Choice):
        event_type = wx.wxEVT_CHOICE
    else:
        event_type = wx.wxEVT_COMBOBOX
    control.SetSelection(idx)
    event = wx.CommandEvent(event_type, control.GetId())
    event.SetEventObject(control)
    event.SetInt(idx)
    event.SetString(control.GetString(idx))
    event.SetExtraLong(1)  # IsSelection()
    control.GetEventHandler().ProcessEvent(event)


def handle_type_ahead_char(control, state: dict, event) -> None:
    """EVT_CHAR handler; *state* holds "buffer" and "last_time"."""
    char = _typed_char(event)
    if not char:
        event.Skip()
        return
    now = time.monotonic()
    elapsed = now - state["last_time"]
    # Space keeps its own action unless it continues a name being typed, and
    # always in a check list, where it ticks the row.
    if char == " " and (
        isinstance(control, wx.CheckListBox)
        or not state["buffer"]
        or elapsed > SEARCH_TIMEOUT_SECONDS
    ):
        event.Skip()
        return
    state["last_time"] = now
    buffer = next_search_buffer(state["buffer"], char, elapsed)
    choices = [control.GetString(i) for i in range(control.GetCount())]
    current = _current_index(control)
    idx, state["buffer"] = search_step(choices, current, buffer)
    if idx is not None and idx != current:
        _select(control, idx)


def bind_incremental_search(control) -> None:
    """Attach multi-letter type-ahead to a list box, check list box, choice or
    read-only combo box.

    A handler bound to the same control later runs first, so one that takes
    typed characters for itself keeps them by not calling Skip()."""
    state = {"buffer": "", "last_time": 0.0}
    control.Bind(wx.EVT_CHAR, lambda event: handle_type_ahead_char(control, state, event))
