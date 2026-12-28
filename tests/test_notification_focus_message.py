"""Activating a notification ends on the message it stands for, by its id."""
from types import SimpleNamespace

import pytest

from core.notification_target import message_id_to_focus
from ui.conversation_panel import message_locate
from ui.conversation_panel.message_locate import MessageLocateMixin

JID = "111@s.whatsapp.net"
OTHER = "222@s.whatsapp.net"


class TestMessageIdToFocus:
    def test_the_id_of_the_toast_message(self):
        assert message_id_to_focus({"id": "C", "remoteJid": JID}, JID) == "C"

    def test_no_key_or_no_id_is_no_target(self):
        assert message_id_to_focus(None, JID) == ""
        assert message_id_to_focus({}, JID) == ""
        assert message_id_to_focus({"id": 5}, JID) == ""

    def test_another_chats_key_is_never_focused_here(self):
        assert message_id_to_focus({"id": "C", "remoteJid": OTHER}, JID) == ""

    def test_an_address_form_of_the_chat_is_the_same_chat(self):
        key = {"id": "C", "remoteJid": "999@lid"}
        assert message_id_to_focus(key, JID, lambda a, b: {a, b} == {JID, "999@lid"}) == "C"
        assert message_id_to_focus(key, JID) == ""          # without a rule, only equality

    def test_a_key_without_a_chat_is_taken_as_the_chats_own(self):
        assert message_id_to_focus({"id": "C"}, JID) == "C"


class _List:
    def __init__(self):
        self.focused = None

    def Focus(self, i): self.focused = i


class _Panel:
    locate_message_row = MessageLocateMixin.locate_message_row
    _set_message_focus_request = MessageLocateMixin._set_message_focus_request
    _focus_after_open = MessageLocateMixin._focus_after_open
    _focus_is_in_this_window = lambda self: self.in_window
    _current_focus = lambda self: self.focus_owner

    def __init__(self, rows, stored=None):
        # rows: the list as it is, separators included, ids in key.id
        self.rows = rows
        self.stored = stored or {}
        self.messages_list = _List()
        self.conversation = {"remoteJid": JID}
        self.in_window = True
        self.focus_owner = "list"
        self.main_window = SimpleNamespace(db=object(), _shutting_down=False)
        self.generic = 0

    def _find_index_by_msg_id(self, mid):
        return next((i for i, m in enumerate(self.rows)
                     if (m.get("key") or {}).get("id") == mid), -1)

    def _focus_message_row(self, i):
        self.messages_list.Focus(i)

    def _resident_message_index(self, message):
        self.rows.insert(0, message)
        return 0


def _m(mid):
    return {"key": {"id": mid}}


SEP = {"_type": "unread_separator", "count": 2}


@pytest.fixture
def jobs(monkeypatch):
    queued = []
    monkeypatch.setattr(message_locate.wx, "CallAfter", lambda fn, *a: queued.append((fn, a)))
    monkeypatch.setattr(message_locate, "stored_message",
                        lambda mw, jid, mid: mw.stored.get(mid))
    monkeypatch.setattr(message_locate.threading, "Thread",
                        lambda target, daemon, name=None: SimpleNamespace(start=target))

    def run():
        while queued:
            fn, a = queued.pop(0)
            fn(*a)
    return run


def _open(panel, mid):
    panel._set_message_focus_request(JID, mid)
    panel._focus_after_open(lambda: setattr(panel, "generic", panel.generic + 1))


def test_focus_lands_on_the_notified_message_not_on_the_separator(jobs):
    panel = _Panel([_m("A"), SEP, _m("B"), _m("C")])
    _open(panel, "B")
    assert panel.messages_list.focused == 2 and panel.generic == 0


def test_scenario_a_then_b_and_c(jobs):
    panel = _Panel([_m("A"), SEP, _m("B"), _m("C")])
    _open(panel, "A")
    assert panel.messages_list.focused == 0
    _open(panel, "C")
    assert panel.messages_list.focused == 3


def test_a_message_older_than_the_page_is_read_in_the_background(jobs):
    panel = _Panel([_m("Z")])
    panel.main_window.stored = {"OLD": _m("OLD")}
    _open(panel, "OLD")
    assert panel.messages_list.focused is None          # nothing happens on the UI thread yet
    jobs()
    assert panel.messages_list.focused == 0 and panel.rows[0]["key"]["id"] == "OLD"


def test_a_deleted_message_falls_back_to_the_normal_focus(jobs):
    panel = _Panel([_m("Z")])
    _open(panel, "GONE")
    jobs()
    assert panel.messages_list.focused is None and panel.generic == 1


def test_no_request_is_the_normal_focus(jobs):
    panel = _Panel([_m("Z")])
    _open(panel, "")
    assert panel.generic == 1 and panel.messages_list.focused is None


def test_a_late_answer_after_another_chat_opened_takes_no_focus(jobs):
    panel = _Panel([_m("Z")])
    panel.main_window.stored = {"OLD": _m("OLD")}
    _open(panel, "OLD")
    panel.conversation = {"remoteJid": OTHER}
    jobs()
    assert panel.messages_list.focused is None and panel.generic == 0


def test_a_late_answer_after_a_newer_request_is_dropped(jobs):
    panel = _Panel([_m("Z")])
    panel.main_window.stored = {"OLD": _m("OLD")}
    _open(panel, "OLD")
    panel._set_message_focus_request(JID, "Z")          # the user clicked another notification
    jobs()
    assert panel.messages_list.focused is None


def test_a_late_answer_while_a_dialog_has_the_keyboard_takes_no_focus(jobs):
    panel = _Panel([_m("Z")])
    panel.main_window.stored = {"OLD": _m("OLD")}
    _open(panel, "OLD")
    panel.in_window = False
    jobs()
    assert panel.messages_list.focused is None


def test_the_request_is_served_once(jobs):
    panel = _Panel([_m("A"), _m("B")])
    panel._set_message_focus_request(JID, "B")
    for _ in range(2):
        panel._focus_after_open(lambda: setattr(panel, "generic", panel.generic + 1))
    assert panel.messages_list.focused == 1 and panel.generic == 0


def test_a_request_for_another_chat_does_not_move_this_one(jobs):
    panel = _Panel([_m("A"), _m("B")])
    panel._set_message_focus_request(OTHER, "B")
    panel._focus_after_open(lambda: setattr(panel, "generic", panel.generic + 1))
    assert panel.generic == 1 and panel.messages_list.focused is None


def test_do_open_hands_the_toast_message_to_the_navigation(monkeypatch):
    from core import notification_manager as nm
    calls = []
    mw = SimpleNamespace(
        _window_hidden=False, restore_window=lambda: None,
        _chat_jids_equivalent=lambda a, b: a == b, _normalize_jid=lambda j: j,
        navigate_to_conversation_jid=lambda *a: calls.append(a))
    manager = SimpleNamespace(main_window=mw)
    manager._same_chat = lambda a, b: nm.NotificationManager._same_chat(manager, a, b)
    monkeypatch.setattr(nm.wx, "CallAfter", lambda fn, *a: fn(*a))
    nm.NotificationManager._do_open(manager, JID, {"id": "C", "remoteJid": JID})
    assert calls == [(JID, "", "C")]


def test_the_message_id_travels_to_the_panel_and_only_when_there_is_one(monkeypatch):
    from unittest.mock import Mock
    from main_window.chat_list import ChatListMixin
    mw = SimpleNamespace(
        _window_hidden=False, conversations_panel=Mock(), archived_conversations_panel=Mock(),
        locked_conversations_panel=Mock(), status_panel=Mock(), content_panel=Mock(),
        is_chat_locked=lambda j: False, is_chat_archived=lambda j: False)
    mw.conversations_panel.navigate_to_jid.return_value = True
    import main_window.chat_list as module
    monkeypatch.setattr(module, "hide_side_panels", lambda w: None)
    ChatListMixin.navigate_to_conversation_jid(mw, "x@g.us", "", "C")
    mw.conversations_panel.navigate_to_jid.assert_called_once_with("x@g.us", focus_message_id="C")
    mw.conversations_panel.navigate_to_jid.reset_mock()
    ChatListMixin.navigate_to_conversation_jid(mw, "x@g.us")
    mw.conversations_panel.navigate_to_jid.assert_called_once_with("x@g.us")


class TestTheWindowsIdentityRules:
    def test_c_us_and_the_bridged_lid_and_the_brazilian_ninth_digit(self):
        from core import notification_manager as nm
        from main_window.backfill import BackfillMixin
        from main_window.identity import IdentityMixin
        window = SimpleNamespace(_lid_to_phone={"999@lid": "5511999998888@s.whatsapp.net"},
                                 _phone_to_lid={"5511999998888@s.whatsapp.net": "999@lid"})
        window._normalize_jid = lambda j: IdentityMixin._normalize_jid(j)
        window._jid_address_forms = lambda j: BackfillMixin._jid_address_forms(window, j)
        window._chat_jids_equivalent = lambda a, b: BackfillMixin._chat_jids_equivalent(window, a, b)
        manager = SimpleNamespace(main_window=window)
        same = lambda a, b: nm.NotificationManager._same_chat(manager, a, b)
        phone = "5511999998888@s.whatsapp.net"
        assert same(phone, "5511999998888@c.us")
        assert same(phone, "999@lid")
        assert same("5511999998888@c.us", "551199998888@c.us")      # 9 digits and 8 digits
        assert not same(phone, "5511888887777@c.us")                 # a similar number is not the same chat
        assert not same(phone, "120363@g.us")


def test_a_notification_open_marks_the_chat_read_once():
    """The opening queues its own mark-as-read; focusing a row below the unread
    separator must not start another (the latch is set before focus is scheduled)."""
    import inspect
    from ui.conversation_panel.conversation_navigation import ConversationNavigationMixin
    source = inspect.getsource(ConversationNavigationMixin.navigate_to_conversation)
    latch = source.index("self._unread_sep_marked_read = True")
    assert latch < source.index("wx.CallAfter(self._focus_after_open, _do_focus_messages_list)")
    assert "if take_focus and focus_message_id:" in source[latch - 400:latch]


def test_a_stalled_database_gets_one_reader_and_only_the_newest_request(monkeypatch):
    import threading
    started, answers = [], []
    release = threading.Event()
    monkeypatch.setattr(message_locate.wx, "CallAfter", lambda fn, *a: fn(*a))

    def slow(mw, jid, mid):
        release.wait(5)
        return {"key": {"id": mid}}

    monkeypatch.setattr(message_locate, "stored_message", slow)
    real_thread = threading.Thread

    def counting(target, daemon, name=None):
        started.append(name)
        return real_thread(target=target, daemon=True)

    monkeypatch.setattr(message_locate.threading, "Thread", counting)
    panel = _Panel([_m("Z")])
    for i in range(50):
        panel.locate_message_row(JID, f"OLD{i}", lambda: True, lambda idx, failed: answers.append(idx))
    release.set()
    deadline = threading.Event()
    for _ in range(100):
        if not panel._locate_running:
            break
        deadline.wait(0.05)
    assert len(started) == 1
    assert len(answers) <= 2           # the first read already running, plus the newest


def test_a_bookmark_answered_at_once_overtakes_a_notification_lookup_still_waiting(jobs):
    panel = _Panel([_m("Z"), _m("NOW")])
    panel.main_window.stored = {"OLD": _m("OLD")}
    _open(panel, "OLD")                                  # waits for the reader
    panel.locate_message_row(JID, "NOW", lambda: True, lambda idx, failed: None)   # in the list: answered at once
    jobs()
    assert panel.messages_list.focused is None           # the older answer is dropped


def test_the_user_moving_the_keyboard_meanwhile_keeps_it(jobs):
    """Tab, an arrow into another control or Escape while the message is being
    read: that newer, deliberate move wins over the late answer."""
    panel = _Panel([_m("Z")])
    panel.main_window.stored = {"OLD": _m("OLD")}
    _open(panel, "OLD")
    panel.focus_owner = "message field"         # the user pressed Tab
    jobs()
    assert panel.messages_list.focused is None and panel.generic == 0


def test_a_thread_that_cannot_start_does_not_block_later_lookups(monkeypatch):

    class Broken:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(message_locate, "stored_message", lambda mw, j, m: None)
    monkeypatch.setattr(message_locate.wx, "CallAfter", lambda fn, *a: None)
    panel = _Panel([_m("Z")])
    monkeypatch.setattr(message_locate.threading, "Thread", Broken)
    with pytest.raises(RuntimeError):
        panel.locate_message_row(JID, "OLD", lambda: True, lambda i, f: None)
    assert panel._locate_running is False and panel._locate_waiting is None
