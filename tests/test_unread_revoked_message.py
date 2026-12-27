"""A message deleted for everyone stops counting as unread.

Reported 2026-12-25: a group showed "1 unread message" above a message the user
had already replied to. Another member had sent a message and deleted it: the
chat's count stayed at 1, the divider skips deleted messages, and so it walked
back to the previous received one.
"""

from types import SimpleNamespace

import wx

from core.unread_types import first_unread_index, unread_after_revoke
from main import MainWindow
from ui.conversations import ConversationsPanel

CHAT = "120363000000000000@g.us"


def _msg(mid, t, mine=False, kind="conversation"):
    return {"key": {"id": mid, "fromMe": mine, "remoteJid": CHAT},
            "messageTimestamp": t, "messageType": kind, "message": {kind: "x"}}


def _reported():
    """Theirs (read), my reply, then theirs, which they are about to delete."""
    return [_msg("theirs", 1), _msg("mine", 2, mine=True), _msg("gone", 3, kind="audioMessage")]


def _deleted(message):
    message["messageType"] = "protocolMessage"


def test_the_deleted_message_leaves_no_divider_behind():
    records = _reported()
    count = unread_after_revoke(records, records[2], 1)
    _deleted(records[2])
    assert count == 0
    assert first_unread_index(records, count) == -1


def test_one_of_several_unread_is_taken_out():
    records = [_msg("a", 1), _msg("b", 2), _msg("c", 3)]
    assert unread_after_revoke(records, records[1], 2) == 1


def test_a_message_already_read_leaves_the_count_alone():
    records = [_msg("old", 1), _msg("new", 2)]
    assert unread_after_revoke(records, records[0], 1) == 1


def test_own_unknown_and_already_deleted_messages_change_nothing():
    records = _reported()
    assert unread_after_revoke(records, records[1], 1) == 1
    assert unread_after_revoke(records, _msg("elsewhere", 4), 1) == 1
    _deleted(records[2])
    assert unread_after_revoke(records, records[2], 1) == 1


class _Window:
    _uncount_revoked_unread = MainWindow._uncount_revoked_unread

    def __init__(self, count):
        self.chats = {CHAT: {"unreadCount": count,
                             "messages": {"messages": {"records": _reported()}}}}
        self._new_since_read = {CHAT: count}
        self.saved = []

    def _schedule_save(self, dirty_jid=None):
        self.saved.append(dirty_jid)


def test_the_live_revoke_lowers_the_chat_count_and_the_arrival_counter():
    window = _Window(1)
    records = window.chats[CHAT]["messages"]["messages"]["records"]
    window._uncount_revoked_unread(CHAT, records[2])
    assert window.chats[CHAT]["unreadCount"] == 0
    assert window._new_since_read[CHAT] == 0
    assert window.saved == [CHAT]


def test_a_chat_marked_unread_by_hand_keeps_its_mark():
    window = _Window(1)
    window.chats[CHAT]["_marked_unread"] = True
    records = window.chats[CHAT]["messages"]["messages"]["records"]
    window._uncount_revoked_unread(CHAT, records[2])
    assert window.chats[CHAT]["unreadCount"] == 1


class _Events(_Window):
    """The live revoke, from the event that carries it."""
    _apply_remote_revoke = MainWindow._apply_remote_revoke
    # Its own tests cover the other stored copies and the notification.
    def _revoke_stored_copies(self, *args):
        pass

    def __init__(self):
        super().__init__(2)
        self._normalize_jid = lambda jid: jid
        self.chats[CHAT]["messages"]["messages"]["records"].append(_msg("last", 4))
        self._msg_bg_executor = SimpleNamespace(submit=lambda fn: None)
        self.db = None
        self._lid_to_phone = {}
        self._phone_to_lid = {}

    def _schedule_set_chats(self):
        pass


def test_the_revoke_event_uncounts_once_however_often_it_arrives(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a: fn(*a))
    window = _Events()
    existing = window.chats[CHAT]["messages"]["messages"]["records"][2]
    deletion = _msg("gone", 5, kind="protocolMessage")
    deletion["message"] = {"protocolMessage": {"type": 3}}
    for _ in range(2):
        assert window._apply_remote_revoke(existing, deletion, CHAT)
    assert window.chats[CHAT]["unreadCount"] == 1


def test_the_open_conversation_is_told_about_the_deleted_message():
    calls = []
    panel = SimpleNamespace(
        _stop_playback_for_removed_messages=lambda ids: None,
        _focused_msg_id=lambda: None,
        _repaint_message_rows=lambda ids: True,
        _uncount_revoked_below_separator=calls.append)
    ConversationsPanel.on_message_revoked(panel, "gone")
    assert calls == ["gone"]


class _List:
    def __init__(self, rows):
        self.rows = rows

    def SetItemText(self, idx, text):
        self.rows[idx] = text

    def DeleteItem(self, idx):
        del self.rows[idx]

    def GetFocusedItem(self):
        return -1

    def GetItemCount(self):
        return len(self.rows)

    def Freeze(self):
        pass

    def Thaw(self):
        pass


class _Panel:
    _uncount_revoked_below_separator = ConversationsPanel._uncount_revoked_below_separator
    _dismiss_unread_separator = ConversationsPanel._dismiss_unread_separator
    _is_separator = ConversationsPanel._is_separator

    def __init__(self, *unread):
        separator = {"_type": "unread_separator", "count": len(unread)}
        self._sorted_messages = [_msg("read", 1), separator, *unread]
        self.messages_list = _List([str(n) for n in range(len(self._sorted_messages))])
        self._unread_sep_idx = 1
        self._sep_anchors_read_position = False
        self._first_unread_msg_id = unread[0]["key"]["id"]
        self._first_unread_count = len(unread)

    def _render_message_line(self, sep):
        return f"sep {sep['count']}"


def test_the_separator_goes_with_the_only_unread_message(monkeypatch):
    monkeypatch.setattr(wx, "GetApp", lambda: None)
    gone = _msg("gone", 2)
    panel = _Panel(gone)
    _deleted(gone)
    panel._uncount_revoked_below_separator("gone")
    assert panel._unread_sep_idx == -1
    assert panel._sorted_messages[1] is gone
    assert len(panel.messages_list.rows) == 2


def test_the_separator_counts_one_less(monkeypatch):
    gone = _msg("gone", 2)
    panel = _Panel(gone, _msg("stays", 3))
    _deleted(gone)
    panel._uncount_revoked_below_separator("gone")
    assert panel.messages_list.rows[1] == "sep 1"
    assert panel._first_unread_count == 1


def test_deleting_a_message_above_the_separator_changes_nothing():
    panel = _Panel(_msg("unread", 2))
    panel._uncount_revoked_below_separator("read")
    assert panel._unread_sep_idx == 1 and panel._first_unread_count == 1
