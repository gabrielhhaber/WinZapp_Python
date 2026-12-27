"""The emoji search index is built when first needed, not when the module is
imported: building it took 140 ms of every start of the app."""

import importlib.util
import threading

import pytest

import ui.dialogs.emoji_picker as picker


@pytest.fixture(autouse=True)
def _no_build_left_running():
    """One test's background build must not finish inside the next one."""
    yield
    for thread in threading.enumerate():
        if thread.name in ("emoji-index", "emoji-index-wait"):
            thread.join(10)
    assert picker._WARMING is False


def test_nothing_is_built_at_import():
    # A copy loaded now: the module the other tests use may have been searched.
    spec = importlib.util.spec_from_file_location("ui.dialogs.emoji_picker_fresh", picker.__file__)
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert fresh._SEARCH_INDEXES is None and not fresh._WARMING
    assert not fresh.search_indexes_ready()


def test_the_first_search_builds_it_once_and_finds_the_same_rows(monkeypatch):
    monkeypatch.setattr(picker, "_SEARCH_INDEXES", None)
    labels = [key for key, _ in picker.EMOJI_CATEGORIES]
    first = picker.filter_emojis("dog", 0, labels)
    built = picker._SEARCH_INDEXES
    assert built is not None and picker._search_indexes() is built
    assert first == picker.filter_emojis("dog", 0, labels)
    assert any("🐶" in row or "🐕" in row for row in first)


def test_warming_in_the_background_gives_the_index_and_is_not_repeated(monkeypatch):
    monkeypatch.setattr(picker, "_SEARCH_INDEXES", None)
    picker.warm_search_indexes()
    for thread in threading.enumerate():
        if thread.name == "emoji-index":
            thread.join(10)
    assert picker._SEARCH_INDEXES is not None
    before = threading.active_count()
    picker.warm_search_indexes()
    assert threading.active_count() == before


def test_a_search_racing_the_warmup_builds_once_and_sees_the_full_index(monkeypatch):
    calls = []
    real = picker._build_search_index

    def counting():
        calls.append(1)
        return real()

    monkeypatch.setattr(picker, "_build_search_index", counting)
    monkeypatch.setattr(picker, "_SEARCH_INDEXES", None)
    picker.warm_search_indexes()
    labels = [key for key, _ in picker.EMOJI_CATEGORIES]
    found = picker.filter_emojis("dog", 0, labels)       # typed right away, while it builds
    assert found and len(calls) == 1


def test_a_failed_background_build_is_tried_again_by_the_search(monkeypatch):
    real = picker._build_search_index
    state = {"n": 0}

    def flaky():
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("boom")
        return real()

    monkeypatch.setattr(picker, "_build_search_index", flaky)
    monkeypatch.setattr(picker, "_SEARCH_INDEXES", None)
    picker.warm_search_indexes()
    for thread in threading.enumerate():
        if thread.name == "emoji-index":
            thread.join(10)
    assert picker._SEARCH_INDEXES is None               # nothing half-built is kept
    labels = [key for key, _ in picker.EMOJI_CATEGORIES]
    assert picker.filter_emojis("dog", 0, labels)


class _List:
    def __init__(self):
        self.rows, self.calls, self.frozen = [], [], 0

    def Freeze(self):
        self.frozen += 1

    def Thaw(self):
        self.frozen -= 1

    def DeleteAllItems(self):
        assert self.frozen
        self.rows = []
        self.calls.append("clear")

    def Append(self, row):
        assert self.frozen
        self.rows.append(row)

    def GetItemCount(self):
        return len(self.rows)

    def Focus(self, index):
        self.calls.append(("focus", index))

    def Select(self, index):
        self.calls.append(("select", index))

    def SetFocus(self):
        self.calls.append("take focus")


class _Search:
    def __init__(self, text):
        self.text = text

    def SetFocus(self):
        pass

    def SelectAll(self):
        pass

    def GetValue(self):
        return self.text


class _Dialog:
    """What _populate() and its waiting use, without a window."""
    _populate = picker.EmojiPickerDialog._populate
    _populate_when_index_ready = picker.EmojiPickerDialog._populate_when_index_ready
    _refill = picker.EmojiPickerDialog._refill
    _index_ready = picker.EmojiPickerDialog._index_ready
    _on_search_enter = picker.EmojiPickerDialog._on_search_enter
    _on_search_changed = picker.EmojiPickerDialog._on_search_changed
    _on_category_changed = picker.EmojiPickerDialog._on_category_changed
    _go_to_results = picker.EmojiPickerDialog._go_to_results

    def __init__(self, text):
        self._search = _Search(text)
        self._list = _List()
        self._category = type("C", (), {"GetSelection": lambda self: 0})()
        self._i18n = type("I", (), {"t": lambda self, key: key})()
        self._enter_when_ready = False
        self.in_search = True
        self._selected_emoji = "old"
        self.status = ["3 results"]
        self._result_status = type("S", (), {"SetLabel": lambda _s, text, d=self: d.status.append(text)})()
        self._waiting_for_index = False
        self._index_failed = False
        self.populated = []
        self.alive = True

    def _search_has_focus(self):
        return self.in_search

    def __bool__(self):
        return self.alive


def test_typing_while_the_index_builds_does_not_wait_and_is_searched_when_ready(monkeypatch):
    import wx
    monkeypatch.setattr(picker, "_SEARCH_INDEXES", None)
    started = []
    monkeypatch.setattr(picker.threading, "Thread",
                        lambda target, name, daemon: type("T", (), {"start": lambda self: started.append(target)})())
    dialog = _Dialog("do")
    dialog._populate()
    dialog._search.text = "dog"                 # typed meanwhile
    dialog._populate()
    assert dialog._selected_emoji == "" and dialog.status[-1] == ""
    assert len(started) == 1 and dialog._waiting_for_index      # one waiter, the window thread never built it
    calls = []
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a: calls.append((fn, a)))
    monkeypatch.setattr(picker, "_search_indexes", lambda: None)
    started[0]()                                 # the waiter finishes
    assert calls and calls[0][1] == (False,)
    seen = []
    dialog._populate = lambda: seen.append(dialog._search.text)
    dialog._index_ready(*calls[0][1])
    assert seen == ["dog"] and not dialog._waiting_for_index     # the last query is the one searched


def test_a_dialog_closed_while_waiting_is_left_alone(monkeypatch):
    dialog = _Dialog("dog")
    dialog._waiting_for_index = True
    dialog.alive = False
    dialog._populate = lambda: (_ for _ in ()).throw(AssertionError("populated a closed dialog"))
    dialog._index_ready(False)
    assert not dialog._waiting_for_index


@pytest.fixture
def building(monkeypatch):
    """The index is being built and the picker is waiting for it. Returns the
    bells rung."""
    import wx
    bells = []
    monkeypatch.setattr(wx, "Bell", lambda: bells.append(1))
    monkeypatch.setattr(picker, "_SEARCH_INDEXES", None)
    monkeypatch.setattr(picker, "warm_search_indexes", lambda: None)
    monkeypatch.setattr(_Dialog, "_populate_when_index_ready",
                        lambda self: setattr(self, "_waiting_for_index", True))
    return bells


def _ready(monkeypatch):
    monkeypatch.setattr(picker, "_SEARCH_INDEXES", picker._build_search_index())


def test_enter_before_the_index_is_ready_goes_to_the_results_when_they_arrive(building, monkeypatch):
    dialog = _Dialog("dog")
    dialog._populate()
    dialog._on_search_enter(None)
    assert not building and "take focus" not in dialog._list.calls
    _ready(monkeypatch)
    assert dialog._list.frozen == 0, "waiting must not leave the list frozen"
    dialog._index_ready(False)
    assert dialog._list.rows and not building and dialog._list.frozen == 0
    assert dialog._list.calls[-3:] == [("focus", 0), ("select", 0), "take focus"]


@pytest.mark.parametrize("then", ["_on_search_changed", "_on_category_changed"])
def test_an_enter_followed_by_something_else_does_not_move_the_focus(building, monkeypatch, then):
    dialog = _Dialog("dog")
    dialog._populate()
    dialog._on_search_enter(None)
    getattr(dialog, then)(None)
    _ready(monkeypatch)
    dialog._index_ready(False)
    assert dialog._list.rows and "take focus" not in dialog._list.calls and not building


def test_an_enter_does_not_pull_back_someone_who_left_the_field(building, monkeypatch):
    dialog = _Dialog("dog")
    dialog._populate()
    dialog._on_search_enter(None)
    dialog.in_search = False
    _ready(monkeypatch)
    dialog._index_ready(False)
    assert "take focus" not in dialog._list.calls and not building


def test_a_failed_build_gives_no_results_and_an_early_enter_the_bell(building):
    dialog = _Dialog("dog")
    dialog._populate()
    dialog._on_search_enter(None)
    dialog._index_ready(True)
    assert dialog._list.rows == [] and dialog.status[-1] == "emoji_picker_search_no_results"
    assert building == [1]


def test_a_failed_build_does_not_outlive_an_index_that_became_ready(building, monkeypatch):
    dialog = _Dialog("dog")
    dialog._index_failed = True
    _ready(monkeypatch)
    dialog._populate()
    assert dialog._list.rows


def test_an_index_ready_after_the_query_was_erased_leaves_the_list_alone(building, monkeypatch):
    dialog = _Dialog("d")
    dialog._populate()
    dialog._search.text = ""
    dialog._on_search_changed(None)
    before = list(dialog._list.calls)
    _ready(monkeypatch)
    dialog._index_ready(False)
    assert dialog._list.calls == before, "the row being read would jump back to the first"


def test_enter_on_an_erased_query_acts_at_once_while_the_index_builds(building):
    dialog = _Dialog("d")
    dialog._populate()
    dialog._search.text = ""
    dialog._on_search_changed(None)
    dialog._on_search_enter(None)
    assert not dialog._enter_when_ready
    assert building == [1] or "take focus" in dialog._list.calls


def test_no_thread_for_the_build_does_not_break_the_picker(monkeypatch):
    class NoThread:
        def __init__(self, **_kwargs):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(picker, "_SEARCH_INDEXES", None)
    monkeypatch.setattr(picker.threading, "Thread", NoThread)
    picker.warm_search_indexes()
    assert picker._WARMING is False
    dialog = _Dialog("dog")
    dialog._populate()
    assert dialog._waiting_for_index is False


def test_the_edit_box_inside_the_search_field_counts_as_the_field(monkeypatch):
    import wx

    class Win:
        def __init__(self, parent=None):
            self.parent = parent

        def GetParent(self):
            return self.parent

    dialog = Win()
    dialog._search = Win(dialog)
    has_focus = lambda: picker.EmojiPickerDialog._search_has_focus(dialog)
    for focused, expected in ((dialog._search, True), (Win(dialog._search), True),
                              (Win(dialog), False), (None, False), (Win(), False)):
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda f=focused: f))
        assert has_focus() is expected
