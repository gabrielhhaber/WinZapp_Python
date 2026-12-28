"""ui/dialogs/checked_order_list.py: the ticked, ordered list of the copy
format window and the virtual buffer's chat announcement window."""

import pytest
import wx

from ui.dialogs.checked_order_list import CheckedOrderListMixin
from ui.dialogs.copy_format_dialog import CopyFormatDialog
from ui.dialogs.vb_chat_announcement_dialog import VbChatAnnouncementDialog


class FakeList:
    """The rows, and the check event wx fires for every CheckItem."""

    def __init__(self, owner):
        self.owner, self.rows, self.focused, self.refocused = owner, [], 0, 0

    def Freeze(self): pass
    def Thaw(self): pass
    def Select(self, index): pass
    def DeleteAllItems(self): self.rows = []
    def InsertItem(self, index, text): self.rows.insert(index, [text, False])
    def IsItemChecked(self, index): return self.rows[index][1]
    def GetFocusedItem(self): return self.focused
    def Focus(self, index): self.focused = index
    def SetFocus(self): self.refocused += 1

    def CheckItem(self, index, on):
        self.rows[index][1] = on
        self.owner._on_checked(Event(index=index))


class Event:
    def __init__(self, index=0, key=0, alt=False, shift=False, ctrl=False):
        self.index, self.key, self.skipped = index, key, False
        self.alt, self.shift, self.ctrl = alt, shift, ctrl

    def GetIndex(self): return self.index
    def GetKeyCode(self): return self.key
    def AltDown(self): return self.alt
    def ShiftDown(self): return self.shift
    def ControlDown(self): return self.ctrl
    def HasAnyModifiers(self): return self.alt or self.shift or self.ctrl
    def Skip(self): self.skipped = True


class Output:
    def __init__(self): self.said = []
    def output(self, text, interrupt=False): self.said.append(text)


def _window(always=frozenset(), modifiers=False):
    class Window(CheckedOrderListMixin):
        ALWAYS_CHECKED = always
        SPACE_WITH_MODIFIERS = modifiers

        def _label(self, name): return name.upper()

    window = Window()
    window._mw, window._rendering = Output(), False
    window._order, window._checked = ["a", "b", "c"], {"a"}
    window._list = FakeList(window)
    window._render(0)
    return window


def test_drawing_the_rows_changes_no_choice():
    window = _window()
    assert window._list.rows == [["A", True], ["B", False], ["C", False]]
    assert window._checked == {"a"}


def test_space_toggles_the_focused_row():
    window = _window()
    window._list.focused = 1
    window._on_list_key(Event(key=wx.WXK_SPACE))
    assert window._checked == {"a", "b"}
    window._on_list_key(Event(key=wx.WXK_SPACE))
    assert window._checked == {"a"}


def test_a_name_always_used_stays_ticked_even_by_a_click():
    window = _window(always=frozenset({"a"}))
    window._on_list_key(Event(key=wx.WXK_SPACE))
    assert window._list.rows[0][1] is True
    window._list.CheckItem(0, False)
    assert window._list.rows[0][1] is True and window._checked == {"a"}


@pytest.mark.parametrize("key, start, order, focused", [
    (wx.WXK_DOWN, 0, ["b", "a", "c"], 1),
    (wx.WXK_UP, 2, ["a", "c", "b"], 1),
])
def test_alt_shift_arrows_move_the_row_and_say_it(key, start, order, focused):
    window = _window()
    window._list.focused = start
    name = window._order[start]
    window._on_list_key(Event(key=key, alt=True, shift=True))
    assert window._order == order and window._list.focused == focused
    assert window._mw.said == [name.upper()]
    assert window._checked == {"a"}


def test_the_end_of_the_list_says_nothing():
    window = _window()
    window._on_list_key(Event(key=wx.WXK_UP, alt=True, shift=True))
    assert window._mw.said == [] and window._order == ["a", "b", "c"]


def test_other_keys_go_on_to_the_control():
    window = _window()
    for event in (Event(key=wx.WXK_DOWN), Event(key=wx.WXK_SPACE, ctrl=True),
                  Event(key=wx.WXK_UP, alt=True, shift=True, ctrl=True)):
        window._on_list_key(event)
        assert event.skipped


def test_space_with_a_modifier_toggles_where_the_window_says_so():
    window = _window(modifiers=True)
    event = Event(key=wx.WXK_SPACE, ctrl=True)
    window._on_list_key(event)
    assert not event.skipped and window._checked == set()


def test_what_each_window_chose():
    assert CopyFormatDialog.SPACE_WITH_MODIFIERS and not CopyFormatDialog.ALWAYS_CHECKED
    assert not VbChatAnnouncementDialog.SPACE_WITH_MODIFIERS
    assert VbChatAnnouncementDialog.ALWAYS_CHECKED == {"name"}
