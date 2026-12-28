"""Window-free checks for the settings search: folding and entry collection."""

import types

import pytest
import wx
from core.checklist_control import ChecklistCtrl
from ui.dialogs.settings_pages import (SearchEntry, SettingsPages, _fold, collect_entries,
                                       select_found_row)


class _Node:
    """Mixin giving a wx control the few calls collect_entries makes."""

    def __init__(self, text="", name="", shown=True, children=()):
        self._text, self._name, self._shown = text, name, shown
        self._children = list(children)

    def IsShown(self):
        return self._shown

    def GetChildren(self):
        return self._children

    def GetLabelText(self):
        return self._text

    def GetName(self):
        return self._name


class _Panel(_Node, wx.Panel):
    pass


class _Static(_Node, wx.StaticText):
    pass


class _Check(_Node, wx.CheckBox):
    pass


class _Choice(_Node, wx.Choice):
    pass


def _collect(*children):
    return collect_entries(_Panel(children=children), 3, "Audio")


def test_fold_ignores_accents_and_case():
    assert _fold("Áudio") == _fold("audio") == "audio"
    assert _fold(None) == ""


def test_search_entry_folds_category_and_label():
    entry = SearchEntry(1, "Áudio", "Volume", None)
    assert entry.folded == "audio volume"


def test_checkbox_uses_its_own_label():
    entries = _collect(_Check("Play in sequence"))
    assert [e.label for e in entries] == ["Play in sequence"]
    assert entries[0].page_index == 3 and entries[0].category == "Audio"


def test_caption_is_attached_to_the_next_captioned_control():
    choice = _Choice()
    entries = _collect(_Static("Output device"), choice)
    assert [(e.label, e.control) for e in entries] == [("Output device", choice)]


def test_caption_is_used_once():
    entries = _collect(_Static("Output device"), _Choice(), _Choice(name="Input device"))
    assert [e.label for e in entries] == ["Output device", "Input device"]


def test_default_wx_names_are_dropped():
    assert _collect(_Choice(name="choice")) == []


def test_hidden_controls_are_skipped():
    entries = _collect(_Check("Hidden", shown=False), _Check("Shown"))
    assert [e.label for e in entries] == ["Shown"]


def test_nested_panels_are_walked():
    inner = _Panel(children=[_Check("Deep option")])
    assert [e.label for e in _collect(inner)] == ["Deep option"]


def test_caption_loses_its_trailing_colon():
    entries = _collect(_Static("Output device:"), _Choice())
    assert [e.label for e in entries] == ["Output device"]


class _List(_Node, ChecklistCtrl):
    def __init__(self, rows):
        _Node.__init__(self)
        self._rows = rows

    @property
    def labels(self):
        return self._rows


def test_a_checklist_is_searched_by_caption_and_rows():
    lst = _List(["Clearing chats", "Deleting chats"])
    entries = _collect(_Static("Ask before:"), lst)
    assert [e.label for e in entries] == ["Ask before", "Clearing chats", "Deleting chats"]
    assert all(e.control is lst for e in entries)


class _Radios(_Node, wx.RadioBox):
    pass


def test_a_radio_box_is_found_by_its_own_label():
    """As the names of a page not built yet list it (settings_search_names)."""
    radios = _Radios("Spell checking")
    assert [(e.label, e.control) for e in _collect(radios)] == [("Spell checking", radios)]


class _RowList(_List):
    """A checklist that notes the row it is put on, and when it is focused."""

    def __init__(self, rows):
        super().__init__(rows)
        self.steps = []

    def __bool__(self):
        return True     # as a control that exists; a stub has no window behind it

    def select_row(self, index):
        self.steps.append(("row", index))

    def SetFocus(self):
        self.steps.append("focus")


@pytest.mark.parametrize("label, steps", [
    ("Deleting chats", [("row", 1)]),
    ("Clearing chats", [("row", 0)]),
    ("Ask before", []),         # the list's own caption: no row is meant
])
def test_a_result_puts_the_list_on_its_row(label, steps):
    lst = _RowList(["Clearing chats", "Deleting chats"])
    select_found_row(lst, label)
    assert lst.steps == steps


@pytest.mark.parametrize("control", [None, _Check("Deleting chats")])
def test_any_other_control_is_left_as_it_is(control):
    select_found_row(control, "Deleting chats")


def _activate(monkeypatch, entry, located=None):
    """Choose `entry` in the results list; what CallAfter was given runs."""
    monkeypatch.setattr(wx, "CallAfter", lambda call, *args: call(*args))
    book = types.SimpleNamespace(
        _found=[entry], _results=types.SimpleNamespace(GetSelection=lambda: 0),
        _search=types.SimpleNamespace(ChangeValue=lambda text: None),
        _show_results=lambda shown: None, _end_search=lambda: None,
        SetSelection=lambda index: None, GetPage=lambda index: None,
        _locate=lambda found: located, _focus_control=SettingsPages._focus_control)
    SettingsPages._on_result_activated(book, None)


def test_a_row_of_a_built_page_is_selected_before_the_focus(monkeypatch):
    lst = _RowList(["Clearing chats", "Deleting chats"])
    _activate(monkeypatch, SearchEntry(3, "Interface", "Deleting chats", lst))
    assert lst.steps == [("row", 1), "focus"]


def test_a_row_found_by_name_is_selected_once_its_page_is_built(monkeypatch):
    lst = _RowList(["Clearing chats", "Deleting chats"])
    _activate(monkeypatch, SearchEntry(3, "Interface", "Deleting chats", None), located=lst)
    assert lst.steps == [("row", 1), "focus"]


def test_a_row_in_the_window_of_a_button_is_selected_before_it_opens(monkeypatch):
    lst = _RowList(["Clearing chats", "Deleting chats"])
    opened = lambda control: control.steps.append("opened")
    _activate(monkeypatch, SearchEntry(3, "Interface", "Deleting chats", lst, opener=opened))
    assert lst.steps == [("row", 1), "opened"]
