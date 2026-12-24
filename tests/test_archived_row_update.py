"""A message in an archived chat updates its row, not every chat of the account.

The archived chat has no row in the conversations list, so move_chat_row_to_top()
used to refuse and the caller rebuilt both lists: 2,120 of the 2,121 refusals of
that kind in two days of use were archived groups.
"""

import pytest

import main as main_module
from main import MainWindow
from main_window import chat_row_position
from tests.test_chat_row_move_to_top import _chat, _Panel, _Win


@pytest.fixture(autouse=True)
def _no_wx_app(monkeypatch):
    monkeypatch.setattr(main_module.wx.Window, "FindFocus", staticmethod(lambda: None))


class _ArchiveWin(_Win):
    def __init__(self, order, pinned=(), search="", conv_filter="all"):
        super().__init__(_panel([("main@s", 5000)]), pinned=pinned)
        self.archived_conversations_panel = _panel(order, search, conv_filter)
        for chat in self.archived_conversations_panel.chats_list:
            self.chats[chat["remoteJid"]] = chat
        self.unarchived, self.locked = set(), set()

    def is_chat_archived(self, jid):
        assert isinstance(jid, str)
        return jid not in self.unarchived

    def is_chat_locked(self, jid):
        return jid in self.locked

    def _build_archived_item_text(self, chat, name):
        return self._build_chat_item_text(chat, name)

    @property
    def shown(self):
        return self.archived_conversations_panel._displayed_jids

    @property
    def rows(self):
        return self.archived_conversations_panel.conversations_list.rows


def _panel(order, search="", conv_filter="all"):
    names = [jid.split("@")[0] for jid, _ in order]
    return _Panel([_chat(j, ts) for j, ts in order], names,
                  [f"{n}|ts={ts}" for n, (_, ts) in zip(names, order)],
                  search=search, conv_filter=conv_filter)


ORDER = [("a@g.us", 300), ("b@g.us", 200), ("c@g.us", 100)]


def test_an_archived_chat_rises_in_its_own_list():
    win = _ArchiveWin(ORDER)
    win.chats["c@g.us"]["t"] = 999
    assert win.move_chat_row_to_top("c@g.us") is True
    assert win.shown == ["c@g.us", "a@g.us", "b@g.us"]
    assert win.rows == ["c|ts=999", "a|ts=300", "b|ts=200"]
    assert win.build_calls == ["c@g.us"]
    panel = win.archived_conversations_panel
    for chats, names in ((panel.chats_list, panel.chat_names),
                         (panel._all_chats_list, panel._all_chat_names)):
        assert [c["remoteJid"] for c in chats] == win.shown
        assert names == ["c", "a", "b"]
    assert win.conversations_panel.conversations_list.calls == []


def test_the_first_archived_chat_only_changes_its_text():
    win = _ArchiveWin(ORDER)
    win.chats["a@g.us"]["t"] = 999
    assert win.move_chat_row_to_top("a@g.us") is True
    assert win.archived_conversations_panel.conversations_list.calls == [("SetItem", 0)]


def test_a_receipt_lower_in_the_list_only_changes_its_text():
    win = _ArchiveWin(ORDER)
    win.chats["b@g.us"]["t"] = 201
    assert win.move_chat_row_to_top("b@g.us") is True
    assert win.shown == [j for j, _ in ORDER] and win.rows[1] == "b|ts=201"


def test_the_focused_chat_keeps_the_focus():
    win = _ArchiveWin(ORDER)
    lst = win.archived_conversations_panel.conversations_list
    lst.focused = 1
    win.chats["c@g.us"]["t"] = 999
    win.move_chat_row_to_top("c@g.us")
    assert win.shown[lst.focused] == "b@g.us"


def test_an_archived_chat_stops_below_the_pinned_ones():
    win = _ArchiveWin(ORDER, pinned=["a@g.us"])
    win.chats["c@g.us"]["t"] = 999
    assert win.move_chat_row_to_top("c@g.us") is True
    assert win.shown == ["a@g.us", "c@g.us", "b@g.us"]


@pytest.mark.parametrize("prepare", [
    lambda w: w.unarchived.add("c@g.us"),
    lambda w: w.locked.add("c@g.us"),
    lambda w: w.archived_conversations_panel.chat_names.pop() and
    w.archived_conversations_panel._all_chat_names.pop(),
    lambda w: w.archived_conversations_panel._displayed_jids.reverse(),
    lambda w: w.chats.__setitem__("c@g.us", _chat("c@g.us", 999)),
])
def test_anything_unsure_is_left_to_the_full_rebuild(prepare):
    win = _ArchiveWin(ORDER)
    win.chats["c@g.us"]["t"] = 999
    prepare(win)
    assert win.move_chat_row_to_top("c@g.us") is False
    assert win.archived_conversations_panel.conversations_list.calls == []


@pytest.mark.parametrize("view", [{"search": "x"}, {"conv_filter": "unread"}])
def test_a_filtered_archive_is_left_to_the_full_rebuild(view):
    win = _ArchiveWin(ORDER, **view)
    win.chats["c@g.us"]["t"] = 999
    assert win.move_chat_row_to_top("c@g.us") is False


def test_a_late_message_between_two_others_is_left_to_the_full_rebuild():
    win = _ArchiveWin(ORDER)
    win.chats["c@g.us"]["t"] = 250
    assert win.move_chat_row_to_top("c@g.us") is False


def test_a_receipt_in_the_conversations_list_does_not_rebuild_it():
    win = _Win(_panel(ORDER))
    win.chats["b@g.us"]["t"] = 201
    assert win.move_chat_row_to_top("b@g.us") is True
    assert win.conversations_panel.conversations_list.calls == [("SetItem", 1)]


def test_the_place_found_is_the_one_a_full_sort_gives():
    for row in range(3):
        for ts in (50, 100, 150, 200, 250, 300, 350):
            win = _ArchiveWin(ORDER)
            win.chats[ORDER[row][0]]["t"] = ts
            chats = win.archived_conversations_panel._all_chats_list
            names = win.archived_conversations_panel._all_chat_names
            target = chat_row_position._target_row(win, chats, names, row)
            order = sorted(zip(chats, names), key=lambda p: win._chat_sort_key(*p))
            if target is not None:
                assert order[target][0] is chats[row]


def test_the_real_window_has_what_the_module_calls():
    for name in ("_build_archived_item_text", "is_chat_archived", "is_chat_locked",
                 "_apply_chat_rows_incrementally", "_chat_sort_key", "_schedule_title_refresh"):
        assert callable(getattr(MainWindow, name))
