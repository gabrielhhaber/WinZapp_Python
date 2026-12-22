"""The emoji search index is built when first needed, not when the module is
imported: building it took 140 ms of every start of the app."""

import threading

import ui.dialogs.emoji_picker as picker


def test_nothing_is_built_at_import(monkeypatch):
    monkeypatch.setattr(picker, "_SEARCH_INDEXES", None)
    # the module level holds no index of its own any more
    assert not hasattr(picker, "_SEARCH_INDEX") and not hasattr(picker, "_NAME_INDEX")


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


class _Search:
    def __init__(self, text):
        self.text = text

    def GetValue(self):
        return self.text


class _Dialog:
    """What _populate() and its waiting use, without a window."""
    _populate = picker.EmojiPickerDialog._populate
    _populate_when_index_ready = picker.EmojiPickerDialog._populate_when_index_ready
    _index_ready = picker.EmojiPickerDialog._index_ready

    def __init__(self, text):
        self._search = _Search(text)
        self._list = type("L", (), {"DeleteAllItems": lambda self: None})()
        self._selected_emoji = "old"
        self.status = ["3 results"]
        self._result_status = type("S", (), {"SetLabel": lambda _s, text, d=self: d.status.append(text)})()
        self._waiting_for_index = False
        self._index_failed = False
        self.populated = []
        self.alive = True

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


def test_a_failed_build_falls_back_to_searching_directly(monkeypatch):
    dialog = _Dialog("dog")
    seen = []
    dialog._populate = lambda: seen.append(dialog._index_failed)
    dialog._index_ready(True)
    assert seen == [True]
