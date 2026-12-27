"""The search box of the starred messages (window and tab) waits for a pause.

Typing used to filter the whole list on every keystroke, on the UI thread, while
the screen reader read the field. Now a pause runs it once; clearing the field
and leaving it are immediate; and an action first brings the list up to date, so
Enter or Open never acts on a row the typing has already moved away from.
"""

import os
import types

from core.debounce import Debouncer
from core.starred_list import StarredEntry
from ui.dialogs.conversation_starred_tab import ConversationStarredTabMixin
from ui.dialogs.starred_messages import StarredMessagesDialog

JID = "5511999990000@s.whatsapp.net"


class _Timers:
    def __init__(self):
        self.pending = []

    def __call__(self, delay, fn):
        timer = types.SimpleNamespace(fn=fn, stopped=False)
        timer.Stop = lambda t=timer: setattr(t, "stopped", True)
        self.pending.append(timer)
        return timer

    def elapse(self):
        due, self.pending = self.pending, []
        for timer in due:
            if not timer.stopped:
                timer.fn()


def _entry(i, text):
    return StarredEntry(JID, {"key": {"id": f"M{i}"}}, text)


class _List:
    def __init__(self):
        self.items, self.selection = [], -1

    def Freeze(self): pass
    def Thaw(self): pass
    def GetCount(self): return len(self.items)
    def Set(self, items): self.items, self.selection = list(items), -1
    def SetSelection(self, index): self.selection = index
    def GetSelection(self): return self.selection


class _Field:
    def __init__(self): self.value = ""
    def GetValue(self): return self.value


def _window():
    timers = _Timers()
    stub = types.SimpleNamespace(
        _entries=[_entry(0, "pizza night"), _entry(1, "pizza place"), _entry(2, "invoice")],
        _shown=[], _loaded=True, _list=_List(), _search=_Field(),
        _i18n=types.SimpleNamespace(t=lambda key: key),
        _open=types.SimpleNamespace(Enable=lambda f: None),
        _unstar=types.SimpleNamespace(Enable=lambda f: None),
        _actions=types.SimpleNamespace(update_buttons=lambda: None),
        _status=types.SimpleNamespace(SetLabel=lambda t: None), shows=0)
    real_show = StarredMessagesDialog._show

    def show(keep=None):
        stub.shows += 1
        return real_show(stub, keep)
    stub._show = show
    stub._selected = lambda: StarredMessagesDialog._selected(stub)
    stub._update_buttons = lambda: None
    stub._on_search = lambda event=None: StarredMessagesDialog._on_search(stub, event)
    stub._search_debouncer = Debouncer(150, stub._on_search, timers)
    return stub, timers


def _type(stub, text):
    stub._search.value = text
    stub._search_debouncer.call()


class TestTyping:
    def test_fast_typing_filters_once_after_the_pause_with_the_latest_text(self):
        stub, timers = _window()
        for text in ("p", "pi", "piz", "pizz", "pizza"):
            _type(stub, text)
        assert stub.shows == 0                      # nothing ran while typing
        timers.elapse()
        assert stub.shows == 1
        assert [e.text for e in stub._shown] == ["pizza night", "pizza place"]

    def test_a_filter_for_text_since_deleted_never_replaces_the_newer_one(self):
        stub, timers = _window()
        _type(stub, "zzz")
        _type(stub, "inv")
        timers.elapse()
        assert [e.text for e in stub._shown] == ["invoice"]

    def test_acting_straight_after_typing_acts_on_the_filtered_list(self):
        stub, timers = _window()
        _type(stub, "invoice")
        # Enter / Open / unstar read the selection at once, before any pause
        assert StarredMessagesDialog._selected(stub).text == "invoice"
        assert [e.text for e in stub._shown] == ["invoice"]
        assert not stub._search_debouncer.pending

    def test_nothing_selected_means_no_action_even_with_a_pending_search(self):
        stub, timers = _window()
        _type(stub, "nomatch")
        stub._list.selection = -1
        assert StarredMessagesDialog._selected(stub) is None
        assert stub._shown == []


class TestWiring:
    def _source(self, rel):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, "client", *rel.split("/")), encoding="utf-8") as fh:
            return fh.read()

    def test_both_search_boxes_use_the_shared_debounced_binding(self):
        for rel, field in (("ui/dialogs/starred_messages.py", "self._search"),
                           ("ui/dialogs/conversation_starred_tab.py", "self._starred_search")):
            src = self._source(rel)
            assert "bind_debounced_search(" in src
            assert f"{field}.Bind(wx.EVT_TEXT" not in src

    def test_the_tab_reads_its_selection_after_flushing(self):
        src = self._source("ui/dialogs/conversation_starred_tab.py")
        body = src.split("def _selected_starred(self):")[1].split("def ")[0]
        assert "_starred_search_debouncer.flush()" in body

    def test_the_window_reads_its_selection_after_flushing(self):
        src = self._source("ui/dialogs/starred_messages.py")
        body = src.split("def _selected(self):")[1].split("def ")[0]
        assert "_search_debouncer.flush()" in body


class TestTabFlush:
    def test_the_tab_flushes_a_pending_search_before_reporting_the_selection(self):
        order = []
        stub = types.SimpleNamespace(
            _starred_search_debouncer=types.SimpleNamespace(flush=lambda: order.append("flush")),
            _starred_list=types.SimpleNamespace(GetSelection=lambda: order.append("read") or 0),
            _starred_shown=["row"])
        assert ConversationStarredTabMixin._selected_starred(stub) == "row"
        assert order == ["flush", "read"]
