"""How the sticker picker behaves (ui/dialogs/sticker_picker.StickerPickerDialog):
its methods on plain stand-ins for the controls. No wx window is created."""

from types import SimpleNamespace

import pytest

import ui.dialogs.sticker_picker as module
from ui.dialogs.sticker_picker import PACK_DELAY_MS, PACKS_AT_ONCE, StickerPickerDialog

import wx

FAVORITES, RECENT, PACK = 0, 1, 2


class _Rows:
    def __init__(self):
        self.rows, self.row, self.focused, self.dropped = [], -1, 0, False

    def Set(self, rows):
        self.rows, self.row = list(rows), -1

    def SetSelection(self, row):
        self.row = row

    def GetSelection(self):
        return self.row

    def Freeze(self):
        pass

    Thaw = Freeze

    def SetFocus(self):
        self.focused += 1

    def is_dropped_down(self):
        return self.dropped


class _Button:
    def __init__(self):
        self.enabled, self.focused = True, False

    def Enable(self, on):
        self.enabled = on

    def HasFocus(self):
        return self.focused


def _sticker(name):
    return {"filehash": name, "accessibilityLabel": name}


class Picker:
    """The dialog without its window: background work waits in `jobs`."""

    def __init__(self, favorites="ABCD", recent="XYZ", packs=60):
        self.jobs, self.said, self.ended = [], [], None
        self._i18n = SimpleNamespace(t=lambda key: key, language="pt-BR")
        self._mw = SimpleNamespace(
            output=self.said.append,
            list_favorite_stickers=lambda: [_sticker(n) for n in favorites],
            list_recent_stickers=lambda: [_sticker(n) for n in recent],
            set_sticker_favorite=lambda favorite, sticker: None,
            forget_recent_sticker=lambda filehash: True)
        self._packs = [{"id": f"p{n}", "name": f"Pack {n}"} for n in range(packs)]
        self._loaded, self._errors, self._loading = {}, {}, set()
        self._stickers, self._favorites, self._shown = [], None, None
        self._changing, self._pack_timer, self.chosen = set(), None, None
        self._choosing = False
        self._source, self._list = _Rows(), _Rows()
        self._source.row = FAVORITES
        for name in ("_send_button", "_add_button", "_remove_button", "_forget_button"):
            setattr(self, name, _Button())

    def _in_background(self, work, done):
        self.jobs.append((work, done))

    def EndModal(self, code):
        self.ended = code

    def finish(self, number=0, error=None):
        work, done = self.jobs.pop(number)
        done(*((None, error) if error else (work(), None)))

    def choose(self, source):
        self._source.row = source
        self._on_source_chosen()

    def opened(self, source=FAVORITES):
        self._load("favorites")
        self._show_source()
        self.finish()
        if source != FAVORITES:
            self.choose(source)
            self.finish()
        return self

    @property
    def selected(self):
        return (self._selected() or {}).get("filehash")


for _name, _method in vars(StickerPickerDialog).items():
    if _name not in vars(Picker) and callable(_method) and not _name.startswith("__"):
        setattr(Picker, _name, _method)


@pytest.fixture
def timers(monkeypatch):
    """wx.CallLater under the test's control: `timers()` lets time pass."""
    waiting = []

    class CallLater:
        def __init__(self, ms, fn):
            assert ms == PACK_DELAY_MS
            self.fn = fn
            waiting.append(self)

        def Stop(self):
            if self in waiting:
                waiting.remove(self)

    def pass_time():
        while waiting:
            waiting.pop(0).fn()
    monkeypatch.setattr(module.wx, "CallLater", CallLater)
    monkeypatch.setattr(module.sticker_store, "fetch_pack",
                        lambda pack, language: [_sticker(pack["id"])])
    pass_time.waiting = waiting
    return pass_time


def _key(code, modifiers=False):
    event = SimpleNamespace(GetKeyCode=lambda: code, HasAnyModifiers=lambda: modifiers, skipped=0)

    def skip():
        event.skipped += 1
    event.Skip = skip
    return event


def test_the_list_says_loading_then_its_stickers_empty_or_what_failed():
    picker = Picker(recent="")
    picker._load("favorites")
    picker._show_source()
    assert picker._list.rows == ["loading"] and not picker._send_button.enabled
    picker.finish()
    assert picker._list.rows == list("ABCD") and picker.selected == "A"
    assert picker._send_button.enabled and picker._remove_button.enabled
    picker.choose(RECENT)
    picker.finish()
    assert picker._list.rows == ["sticker_list_empty"] and picker.selected is None


def test_a_source_that_failed_is_asked_for_again_when_chosen_again():
    picker = Picker().opened()
    picker.choose(RECENT)
    picker.finish(error=ValueError())
    assert picker._list.rows == ["sticker_error_load"] and picker.jobs == []
    picker.choose(FAVORITES)
    picker.choose(RECENT)
    picker.finish()
    assert picker._list.rows == list("XYZ")


def test_an_answer_keeps_the_sticker_the_user_went_to():
    """Enter sends the selected one: it must not change under the user."""
    picker = Picker().opened()
    picker._on_list_key(_key(wx.WXK_DELETE))
    picker._list.SetSelection(2)                        # on C before the answer
    picker.finish()
    assert picker._list.rows == list("BCD") and picker.selected == "C"
    assert picker.said == ["sticker_favorite_removed"]


def test_a_removed_sticker_leaves_the_selection_in_its_place():
    picker = Picker().opened()
    picker._list.SetSelection(3)
    picker._set_favorite(False)
    picker.finish()
    assert picker.selected == "C"


def test_a_favourite_added_elsewhere_does_not_move_the_favourites():
    picker = Picker().opened(RECENT)
    picker._set_favorite(True)
    picker.choose(FAVORITES)
    picker._list.SetSelection(2)
    picker.finish()
    assert picker._list.rows == list("XABCD") and picker.selected == "C"


def test_a_second_press_before_the_answer_changes_nothing():
    picker = Picker().opened(RECENT)
    picker._on_list_key(_key(wx.WXK_DELETE))
    picker._on_list_key(_key(wx.WXK_DELETE))
    assert len(picker.jobs) == 1
    picker.finish()
    assert picker._list.rows == list("YZ") and picker.said == ["sticker_recent_removed"]


def test_a_refused_change_is_said_and_can_be_tried_again():
    picker = Picker().opened()
    picker._set_favorite(False)
    picker.finish(error=ValueError())
    assert picker.said == ["sticker_error_favorite"] and picker._list.rows == list("ABCD")
    picker._set_favorite(False)
    assert len(picker.jobs) == 1


@pytest.mark.parametrize("source,button,action", [
    (RECENT, "_add_button", lambda p: p._set_favorite(True)),
    (FAVORITES, "_remove_button", lambda p: p._set_favorite(False)),
    (RECENT, "_forget_button", lambda p: p._forget_recent()),
])
def test_a_button_about_to_be_disabled_gives_its_focus_to_the_list(source, button, action):
    picker = Picker(favorites="A", recent="X").opened(source)
    getattr(picker, button).focused = True
    action(picker)
    assert picker._list.focused == 0
    picker.finish()
    assert picker._list.focused == 1 and not getattr(picker, button).enabled


def test_another_source_starts_at_its_first_sticker():
    picker = Picker().opened(RECENT)
    picker._list.SetSelection(2)
    picker.choose(FAVORITES)                            # already loaded
    assert picker.selected == "A"


def test_enter_on_the_source_list_goes_to_the_stickers_and_sends_nothing(monkeypatch):
    later = []
    monkeypatch.setattr(module.wx, "CallAfter", later.append)
    picker = Picker().opened()
    picker._list.SetSelection(3)
    picker.choose(RECENT)
    picker.finish()
    assert picker.selected == "X"                       # the first, not the fourth
    event = _key(wx.WXK_RETURN)
    picker._on_source_key(event)
    assert picker._list.focused == 1 and not event.skipped and picker.chosen is None
    picker._source.dropped = True                       # open: Enter only chooses
    picker._on_source_key(event)
    assert picker._list.focused == 1 and event.skipped == 1
    picker._send()                                      # the default button got it too
    assert picker.chosen is None
    later.pop()()
    picker._send()
    assert picker.chosen["filehash"] == "X"
    other = _key(wx.WXK_DOWN)
    picker._source.dropped = False
    picker._on_source_key(other)
    assert other.skipped == 1


def test_arrowing_over_the_packs_loads_only_where_it_stops(timers):
    picker = Picker().opened()
    for source in range(PACK, PACK + 50):
        picker.choose(source)
    assert picker.jobs == [] and len(timers.waiting) == 1
    assert picker._list.rows == ["loading"]
    writes = []
    write = picker._list.Set
    picker._list.Set = lambda rows: (writes.append(rows), write(rows))
    timers()
    assert len(picker.jobs) == 1 and writes == []       # "loading" is not read twice
    picker.finish()
    assert picker.selected == "p49"


def test_few_packs_are_downloaded_at_once_and_the_last_chosen_follows(timers):
    picker = Picker().opened()
    for source in range(PACK, PACK + 5):
        picker.choose(source)
        timers()
    assert len(picker.jobs) == PACKS_AT_ONCE
    picker.finish()                                     # one ends: p4 takes its place
    assert picker._loading == {"pack:p1", "pack:p4"}
    picker.finish(1)
    assert picker.selected == "p4"
    picker.finish()                                     # a late one shows nothing
    assert picker.selected == "p4" and picker.jobs == []


def test_send_closes_with_the_selected_sticker():
    picker = Picker().opened()
    picker._list.SetSelection(1)
    picker._send()
    assert picker.chosen["filehash"] == "B" and picker.ended == wx.ID_OK


def test_an_answer_after_the_window_closed_touches_nothing(monkeypatch):
    class Thread:
        def __init__(self, target, **_kwargs):
            self.start = target
    monkeypatch.setattr(module.threading, "Thread", Thread)
    monkeypatch.setattr(module.wx, "CallAfter", lambda fn: fn())
    seen = []

    class Window:
        alive = True

        def __bool__(self):
            return self.alive
    window = Window()
    run = StickerPickerDialog._in_background
    run(window, lambda: 1, lambda *answer: seen.append(answer))
    run(window, lambda: 1 / 0, lambda result, error: seen.append((result, type(error))))
    window.alive = False
    run(window, lambda: 2, lambda *answer: seen.append(answer))
    assert seen == [(1, None), (None, ZeroDivisionError)]
