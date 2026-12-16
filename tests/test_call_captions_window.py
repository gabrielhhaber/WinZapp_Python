"""The list of the live captions window, on a plain stub: no window is built.

An empty list box is read as "unknown" by screen readers, so the list holds a
sentence until the first caption arrives.
"""

from core import call_captions as cc
from ui.call_captions_window import CallCaptionsWindow


class _List:
    def __init__(self):
        self.rows, self.selection = [], -1

    def Append(self, row):
        self.rows.append(row)

    def Delete(self, index):
        del self.rows[index]
        self.selection = -1

    def SetSelection(self, index):
        self.selection = index

    def Freeze(self):
        pass

    def Thaw(self):
        pass


class _I18n:
    def t(self, key):
        return key


class _Unchecked:
    def GetValue(self):
        return False


class _Window:
    _show_placeholder = CallCaptionsWindow._show_placeholder
    add_entries = CallCaptionsWindow.add_entries

    def __init__(self):
        self._mw = type("Main", (), {"i18n": _I18n()})()
        self._list = _List()
        self._entries = []
        self._speak = _Unchecked()
        self._alive = True
        self._show_placeholder()


def test_the_list_is_never_empty_before_the_first_caption():
    window = _Window()
    assert window._list.rows == ["call_captions_empty"]
    assert window._list.selection == 0
    assert window._entries == []


def test_no_entries_keeps_the_sentence():
    window = _Window()
    window.add_entries([])
    assert window._list.rows == ["call_captions_empty"]


def test_the_first_caption_replaces_the_sentence_and_later_ones_append():
    window = _Window()
    window.add_entries([cc.CaptionEntry("one")])
    assert window._list.rows == ["one"]
    assert window._list.selection == 0
    window._list.selection = -1
    window.add_entries([cc.CaptionEntry("two")])
    assert window._list.rows == ["one", "two"]
    assert window._list.selection == -1
