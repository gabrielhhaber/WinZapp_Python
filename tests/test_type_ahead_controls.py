"""Multi-letter type-ahead (core/combo_search.py) on stub controls: no window
is created. The last test keeps new lists from being built without it."""

import ast
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import wx

from core import combo_search
from core.combo_search import (
    SEARCH_TIMEOUT_SECONDS,
    find_incremental_match,
    handle_type_ahead_char,
    next_search_buffer,
    search_step,
)

NAMES = ["Ana", "Ana Marija", "Bane", "Boris", "Branka", "Đorđe", "Šime"]
CLIENT = Path(__file__).resolve().parents[1] / "client"


class TestMatching:
    def test_case_and_diacritics_are_ignored(self):
        assert find_incremental_match(NAMES, "sim") == 6

    def test_search_wraps_around_from_start(self):
        assert find_incremental_match(NAMES, "an", start=5) == 0

    def test_nothing_matches(self):
        assert find_incremental_match(NAMES, "x") is None
        assert find_incremental_match([], "a") is None
        assert find_incremental_match(NAMES, "") is None

    def test_buffer_expires(self):
        assert next_search_buffer("B", "o", elapsed=SEARCH_TIMEOUT_SECONDS) == "Bo"
        assert next_search_buffer("B", "o", elapsed=SEARCH_TIMEOUT_SECONDS + 0.01) == "o"

    def test_one_letter_cycles_through_its_rows(self):
        assert search_step(NAMES, 2, "b") == (3, "b")
        assert search_step(NAMES, 4, "b") == (2, "b")

    def test_longer_prefix_may_stay_on_the_current_row(self):
        assert search_step(NAMES, 3, "bo") == (3, "bo")

    def test_a_sequence_that_stops_matching_restarts_from_the_last_letter(self):
        assert search_step(NAMES, 2, "bb") == (3, "b")


class _Event:
    def __init__(self, char, ctrl=False, alt=False):
        self.char, self.ctrl, self.alt = char, ctrl, alt
        self.skipped = False

    def GetUnicodeKey(self):
        return ord(self.char) if self.char else wx.WXK_NONE

    def ControlDown(self):
        return self.ctrl

    def AltDown(self):
        return self.alt

    def Skip(self):
        self.skipped = True


class _Control:
    def __init__(self, current=0):
        self.current = current

    def GetCount(self):
        return len(NAMES)

    def GetString(self, idx):
        return NAMES[idx]

    def GetSelection(self):
        return self.current


@pytest.fixture
def typing(monkeypatch):
    control, state, clock = _Control(), {"buffer": "", "last_time": 0.0}, [100.0]
    selected = []

    def select(ctrl, idx):
        ctrl.current = idx
        selected.append(idx)

    monkeypatch.setattr(combo_search, "_select", select)
    monkeypatch.setattr(combo_search.time, "monotonic", lambda: clock[0])

    def press(char, after=0.1, **modifiers):
        clock[0] += after
        event = _Event(char, **modifiers)
        handle_type_ahead_char(control, state, event)
        return event

    return control, press, selected


class TestKeystrokes:
    def test_two_letters_narrow_the_search(self, typing):
        control, press, selected = typing
        assert not press("b").skipped  # consumed: no native jump
        press("r")
        assert NAMES[control.current] == "Branka"
        assert selected == [2, 4]

    def test_a_pause_starts_a_new_search(self, typing):
        control, press, _ = typing
        press("b")
        press("a", after=SEARCH_TIMEOUT_SECONDS + 1)
        assert NAMES[control.current] == "Ana"

    def test_space_continues_a_name(self, typing):
        control, press, _ = typing
        control.current = 6
        for char in "ana m":
            press(char)
        assert NAMES[control.current] == "Ana Marija"

    def test_space_on_its_own_keeps_its_action(self, typing):
        _, press, selected = typing
        assert press(" ").skipped
        assert selected == []

    @pytest.mark.parametrize("event", [
        {"char": "a", "ctrl": True},
        {"char": "a", "alt": True},
        {"char": "\r"},
        {"char": "\x1b"},
        {"char": ""},
    ])
    def test_shortcuts_and_keys_pass_through(self, typing, event):
        _, press, selected = typing
        assert press(**event).skipped
        assert selected == []

    def test_altgr_types_a_letter(self, typing):
        control, press, _ = typing
        press("š", ctrl=True, alt=True)
        assert NAMES[control.current] == "Šime"


class _SentEvent:
    def __init__(self, event_type, _id):
        self.event_type = event_type

    def __getattr__(self, name):  # the Set* calls
        return lambda *args: None


def _wx_control(cls, extended=False, selected=(0,)):
    """A mock limited to what the real wx class has, so calling a method that
    does not exist fails here."""
    control = MagicMock(spec=cls)
    control.HasFlag.side_effect = lambda flag: extended and flag == wx.LB_EXTENDED
    control.GetCount.return_value = len(NAMES)
    control.GetString.side_effect = NAMES.__getitem__
    control.GetSelection.return_value = selected[0]
    if issubclass(cls, wx.ListBox):
        control.GetSelections.return_value = list(selected)
    return control


@pytest.mark.parametrize("cls, event_type", [
    (wx.ListBox, wx.wxEVT_LISTBOX),
    (wx.CheckListBox, wx.wxEVT_LISTBOX),
    (wx.Choice, wx.wxEVT_CHOICE),
    (wx.ComboBox, wx.wxEVT_COMBOBOX),
])
def test_each_control_moves_and_sends_its_own_event(monkeypatch, cls, event_type):
    monkeypatch.setattr(combo_search.wx, "CommandEvent", _SentEvent)
    control = _wx_control(cls)

    handle_type_ahead_char(control, {"buffer": "", "last_time": 0.0}, _Event("b"))

    control.SetSelection.assert_called_once_with(2)
    sent = control.GetEventHandler().ProcessEvent.call_args.args[0]
    assert sent.event_type == event_type


def test_extended_list_ends_with_only_the_found_row_selected(monkeypatch):
    monkeypatch.setattr(combo_search.wx, "CommandEvent", _SentEvent)
    control = _wx_control(wx.ListBox, extended=True, selected=(0, 1))

    handle_type_ahead_char(control, {"buffer": "", "last_time": 0.0}, _Event("b"))

    assert [c.args[0] for c in control.Deselect.call_args_list] == [0, 1]
    control.SetSelection.assert_called_once_with(2)


def test_space_in_a_check_list_still_ticks_the_row():
    event = _Event(" ")
    state = {"buffer": "a", "last_time": float("inf")}

    handle_type_ahead_char(_wx_control(wx.CheckListBox), state, event)

    assert event.skipped


def test_every_list_is_built_with_a_type_ahead_class():
    replaced = {"ListBox", "CheckListBox", "Choice", "ComboBox"}
    offenders = []
    # A list where jumping by name makes no sense (messages, a mention list that
    # sends typing to the message field) says so on the line that builds it.
    opt_out = "# no type-ahead:"
    for path in CLIENT.rglob("*.py"):
        relative = path.relative_to(CLIENT)
        # client/venv is where a checkout keeps its virtualenv: wxPython's own
        # wx.lib is not WinZapp's UI.
        if (relative.parts[0] in ("api", "node", "venv", ".venv")
                or relative.name == "type_ahead_controls.py"):
            continue
        source = path.read_text(encoding="utf-8")
        lines = source.splitlines()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call):
                used = [node.func]
            elif isinstance(node, ast.ClassDef):
                used = node.bases
            else:
                continue
            if opt_out in lines[node.lineno - 1]:
                continue
            offenders += [
                f"{relative.as_posix()}:{node.lineno} wx.{item.attr}"
                for item in used
                if isinstance(item, ast.Attribute) and item.attr in replaced
                and isinstance(item.value, ast.Name) and item.value.id == "wx"
            ]
    assert not offenders, "use core/type_ahead_controls.py:\n" + "\n".join(offenders)


class _Filled:
    def __init__(self, items):
        self.items = list(items)
        self.sets = 0

    def GetCount(self):
        return len(self.items)

    def GetStrings(self):
        return list(self.items)

    def Set(self, items):
        self.sets += 1
        self.items = list(items)


def test_set_items_skips_a_list_already_holding_them():
    from core.type_ahead_controls import set_items
    control = _Filled(["a", "b"])
    assert set_items(control, ("a", "b")) is False
    assert control.sets == 0


@pytest.mark.parametrize("wanted", [["a"], ["a", "c"], ["b", "a"], []])
def test_set_items_replaces_a_list_that_differs(wanted):
    from core.type_ahead_controls import set_items
    control = _Filled(["a", "b"])
    assert set_items(control, wanted) is True
    assert control.items == wanted and control.sets == 1
