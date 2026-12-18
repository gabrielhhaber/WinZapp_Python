"""Which chats count toward the unread tally of the tray icon and window title."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.tray_manager import TrayIcon
from core.unread_badge import (
    DISCOUNT_ARCHIVED_KEY,
    DISCOUNT_MUTED_KEY,
    badge_discount_flags,
    counts_toward_badge,
)
from main_window.chat_actions import ChatActionsMixin
from main_window.window_chrome import WindowChromeMixin


def _settings(archived=None, muted=None, channels=None):
    general = {}
    if archived is not None:
        general[DISCOUNT_ARCHIVED_KEY] = archived
    if muted is not None:
        general[DISCOUNT_MUTED_KEY] = muted
    settings = {"general": general}
    if channels is not None:
        settings["user_interface"] = {"show_channels_in_chat_list": channels}
    return settings


def test_both_discounts_default_to_on():
    assert badge_discount_flags({}) == (True, True)
    assert badge_discount_flags(None) == (True, True)
    assert badge_discount_flags(_settings()) == (True, True)


@pytest.mark.parametrize(
    "archived_opt, muted_opt, archived, muted, expected",
    [
        (True, True, False, False, True),
        (True, True, True, False, False),
        (True, True, False, True, False),
        (False, True, True, False, True),
        (False, True, True, True, False),
        (True, False, False, True, True),
        (True, False, True, True, False),
        (False, False, True, True, True),
    ],
)
def test_counts_toward_badge(archived_opt, muted_opt, archived, muted, expected):
    settings = _settings(archived_opt, muted_opt)
    assert counts_toward_badge(settings, archived=archived, muted=muted) is expected


class _Window:
    def __init__(self, settings, chats, archived=(), muted=(), lid_to_phone=None):
        self.settings = settings
        self.chats = chats
        self._sync_completed = True
        self._deleted_chats = set()
        self._archived = set(archived)
        self._muted = set(muted)
        self._lid_to_phone = lid_to_phone or {}

    def is_chat_archived(self, jid):
        return jid in self._archived

    def is_chat_muted(self, jid):
        return jid in self._muted

    def is_chat_locked(self, jid):
        return False

    def _resolve_contact_name(self, chat):
        return chat.get("name")

    def find_name_through_messages(self, chat):
        return ""

    def find_jid_through_messages(self, chat):
        return ""


def _msgs(n):
    return {"messages": {"records": [{}] * n}}


def _chats():
    return {
        "a@s.whatsapp.net": {"name": "A", "unreadCount": 1, "messages": _msgs(1)},
        "b@s.whatsapp.net": {"name": "B", "unreadCount": 2, "messages": _msgs(2)},
        "c@s.whatsapp.net": {"name": "C", "unreadCount": 4, "messages": _msgs(4)},
    }


def _tray(window):
    return SimpleNamespace(main_window=window)


def _tally(window):
    return TrayIcon._get_unread_info(_tray(window))


def test_tray_leaves_out_muted_and_archived_by_default():
    window = _Window({}, _chats(), archived={"b@s.whatsapp.net"}, muted={"c@s.whatsapp.net"})
    total, names = _tally(window)
    assert (total, names) == (1, ["A"])


def test_tray_counts_them_when_the_options_are_off():
    window = _Window(
        _settings(False, False), _chats(),
        archived={"b@s.whatsapp.net"}, muted={"c@s.whatsapp.net"},
    )
    total, names = _tally(window)
    assert total == 7
    assert sorted(names) == ["A", "B", "C"]


def test_window_title_follows_the_same_rule():
    titles = []

    class Frame(_Window):
        _initial_sync_running = False

        def _format_title(self, unread=0):
            titles.append(unread)
            return "t"

        offline_mode = False
        _tray_status = ""
        tray_icon = None

        def GetTitle(self):
            return "t"

    frame = Frame({}, _chats(), archived={"b@s.whatsapp.net"}, muted={"c@s.whatsapp.net"})
    WindowChromeMixin._update_title(frame)
    assert titles == [1]
    frame = Frame(_settings(False, False), _chats(), archived={"b@s.whatsapp.net"})
    WindowChromeMixin._update_title(frame)
    assert titles[-1] == 3


def _title_count(window):
    titles = []

    class Frame(_Window):
        _initial_sync_running = False
        offline_mode = False
        _tray_status = ""
        tray_icon = None

        def _format_title(self, unread=0):
            titles.append(unread)
            return "t"

        def GetTitle(self):
            return "t"

    frame = Frame(window.settings, window.chats,
                  archived=window._archived, muted=window._muted,
                  lid_to_phone=window._lid_to_phone)
    WindowChromeMixin._update_title(frame)
    return titles[-1]


def _ghost_chats():
    """A visible chat plus the entries the list never renders."""
    return {
        "a@s.whatsapp.net": {"name": "A", "unreadCount": 1, "messages": _msgs(1)},
        "123@newsletter": {"name": "Canal", "unreadCount": 9, "messages": _msgs(9)},
        "status@broadcast": {"name": "Status", "unreadCount": 3, "messages": _msgs(3)},
    }


def test_channel_and_status_unread_never_count_toward_title_or_tray():
    # The ghost "(1)": only the listed conversation may count.
    window = _Window({}, _ghost_chats())
    assert _title_count(window) == 1
    assert _tally(window) == (1, ["A"])


def test_channel_counts_when_channels_are_shown_in_the_list():
    window = _Window(_settings(channels=True), _ghost_chats())
    assert _title_count(window) == 2
    total, names = _tally(window)
    assert total == 10
    assert sorted(names) == ["A", "Canal"]


def test_lid_phone_pair_counts_once():
    chats = {
        "111@lid": {"name": "A", "unreadCount": 1, "messages": _msgs(2)},
        "222@s.whatsapp.net": {"name": "A", "unreadCount": 5, "messages": _msgs(1)},
    }
    window = _Window({}, chats, lid_to_phone={"111@lid": "222@s.whatsapp.net"})
    assert _title_count(window) == 1
    # The copy with more messages renders (the @lid here), so its count is
    # the one that tallies — not both, and not the hidden copy's.
    assert _tally(window) == (1, ["A"])


def test_same_remote_jid_under_two_keys_counts_once():
    chats = {
        "a@s.whatsapp.net": {"name": "A", "remoteJid": "a@s.whatsapp.net",
                             "unreadCount": 2, "messages": _msgs(2)},
        "a@c.us": {"name": "A", "remoteJid": "a@s.whatsapp.net",
                   "unreadCount": 2, "messages": _msgs(2)},
    }
    window = _Window({}, chats)
    assert _title_count(window) == 1
    assert _tally(window) == (2, ["A"])


def test_archived_count_uses_the_same_listed_filter():
    chats = _ghost_chats()
    window = _Window(
        {}, chats,
        archived={"a@s.whatsapp.net", "123@newsletter", "status@broadcast"})
    assert ChatActionsMixin.get_archived_unread_count(window) == 1
    window.settings = _settings(channels=True)
    assert ChatActionsMixin.get_archived_unread_count(window) == 2


def test_restore_window_recalculates_the_title(monkeypatch):
    import ctypes

    from main_window import window_lifecycle

    order = []
    user32 = SimpleNamespace(
        ShowWindow=lambda *a: order.append("show"), SetForegroundWindow=lambda *a: None,
        GetForegroundWindow=lambda: 0, BringWindowToTop=lambda *a: None,
        SetActiveWindow=lambda *a: None)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(
        user32=user32, kernel32=SimpleNamespace(GetCurrentThreadId=lambda: 1)),
        raising=False)
    monkeypatch.setattr(window_lifecycle.wx, "CallAfter",
                        lambda fn, *a, **k: None)
    monkeypatch.setattr(window_lifecycle.wx, "GetTopLevelWindows", lambda: [],
                        raising=False)
    stub = SimpleNamespace(
        GetHandle=lambda: 123, IsShown=lambda: True,
        _sync_tray_icon_with_setting=lambda: None,
        _sync_online_presence=Mock(), _focus_after_restore=Mock(),
        _update_title=Mock(side_effect=lambda: order.append("title")),
        _virtual_buffer_return_jid=None)
    window_lifecycle.WindowLifecycleMixin.restore_window(stub)
    stub._update_title.assert_called_once_with()
    # Before the window shows: NVDA reads the title on focus, so it must
    # already be the fresh one, never the stale "(1)".
    assert order == ["title", "show"]


def test_listed_entries_survive_a_key_merged_away_mid_walk():
    """A sync merging a @lid key into its phone key between the "in" check
    and the read used to raise KeyError out of the title and the tray."""
    from core.unread_badge import listed_chat_entries

    class _MergingChats(dict):
        def __contains__(self, key):
            found = super().__contains__(key)
            if key == "1@lid":
                self.pop(key, None)  # the merge lands right after the check
            return found

    chats = _MergingChats({
        "1@lid": {"remoteJid": "1@lid", "unreadCount": 1},
        "55@s.whatsapp.net": {"remoteJid": "55@s.whatsapp.net", "unreadCount": 1},
    })
    entries = listed_chat_entries(chats, {}, lid_to_phone={"1@lid": "55@s.whatsapp.net"})
    assert len(entries) == 1


def test_window_title_options_default_and_choices():
    from core.unread_badge import (
        title_counts_messages, title_unread_first, title_unread_total)
    assert title_unread_first(None) is False
    assert title_counts_messages({}) is False
    s = {"general": {"window_title_unread_position": "before",
                     "window_title_unread_unit": "messages"}}
    assert title_unread_first(s) is True
    assert title_counts_messages(s) is True
    bad = {"general": {"window_title_unread_position": "x"}}
    assert title_unread_first(bad) is False
    assert title_unread_total({}, [3, 0, 5, -1]) == 2
    assert title_unread_total(s, [3, 0, 5, -1]) == 8
