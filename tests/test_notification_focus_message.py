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

    def GetFocusedItem(self): return self.focused


class _Panel:
    locate_message_row = MessageLocateMixin.locate_message_row
    _set_message_focus_request = MessageLocateMixin._set_message_focus_request
    _focus_after_open = MessageLocateMixin._focus_after_open
    _focus_is_in_this_window = lambda self: self.in_window
    _current_focus = lambda self: self.focus_owner
    _place_in_control = MessageLocateMixin._place_in_control
    _schedule_open_focus = MessageLocateMixin._schedule_open_focus

    def __init__(self, rows, stored=None):
        # rows: the list as it is, separators included, ids in key.id
        self.rows = rows
        self.stored = stored or {}
        self.messages_list = _List()
        self.text = "draft"
        self.message_field = SimpleNamespace(GetValue=lambda: self.text)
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
        # Both at once: the chat under 8 digits, the key an @lid bridged to 9.
        assert same("551199998888@s.whatsapp.net", "999@lid")


@pytest.mark.parametrize("setting", ["messages_list", "message_field"])
def test_a_fresh_opening_ends_on_the_message_and_marks_read_once(jobs, setting):
    """The opening queues its own mark-as-read; focusing a row below the unread
    separator must not start another (the latch is set before focus moves)."""
    generic = []
    panel = _Panel([_m("A"), SEP, _m("B"), _m("C")])
    panel._open_focus_target = lambda: setting
    panel._unread_sep_marked_read = False
    panel._set_message_focus_request(JID, "C")
    panel._schedule_open_focus(True, "C", lambda: generic.append("list"), lambda: generic.append("field"))
    assert panel._unread_sep_marked_read and panel.messages_list.focused is None
    jobs()
    assert panel.messages_list.focused == 3 and generic == []


@pytest.mark.parametrize("setting, expected", [("messages_list", "list"), ("message_field", "field")])
def test_an_ordinary_opening_follows_the_setting_and_leaves_the_latch(jobs, setting, expected):
    generic = []
    panel = _Panel([_m("A")])
    panel._open_focus_target = lambda: setting
    panel._unread_sep_marked_read = False
    panel._set_message_focus_request(JID, "")
    panel._schedule_open_focus(True, "", lambda: generic.append("list"), lambda: generic.append("field"))
    jobs()
    assert generic == [expected] and not panel._unread_sep_marked_read
    panel._schedule_open_focus(False, "", lambda: generic.append("list"), lambda: generic.append("field"))
    jobs()
    assert generic == [expected]                        # take_focus=False moves nothing


def test_the_real_fresh_opening_uses_the_scheduler(monkeypatch):
    """navigate_to_conversation() of a chat that is not open yet, with every
    other step of it stubbed out."""
    from unittest.mock import MagicMock
    from ui.conversation_panel import conversation_navigation as nav
    monkeypatch.setattr(nav, "set_shortcut_label", lambda *a, **k: None)
    monkeypatch.setattr(nav, "effective_unread_count", lambda c: 0)
    monkeypatch.setattr(nav.wx, "CallAfter", lambda *a, **k: None)
    panel = MagicMock()
    panel.conversation, panel._last_open_jid = None, ""
    panel._current_audio_id = None
    panel._outgoing_virtual_messages = {}
    panel.main_window.settings = {}
    nav.ConversationNavigationMixin.navigate_to_conversation(
        panel, {"remoteJid": JID}, focus_message_id="C")
    panel._set_message_focus_request.assert_called_once_with(JID, "C")
    assert panel._schedule_open_focus.call_args.args[:2] == (True, "C")


def test_focus_below_the_separator_does_not_count_as_read_past_it(jobs):
    """Focus() makes the list report the row as focused, which marks the
    separator as passed; the next message would then move it and count from 1."""
    panel = _Panel([_m("A"), SEP, _m("B"), _m("C")])
    panel._sep_anchors_read_position = False

    def focus_row(i):
        panel.messages_list.Focus(i)
        panel._sep_anchors_read_position = True         # what _on_message_focused does

    panel._focus_message_row = focus_row
    _open(panel, "C")
    assert panel.messages_list.focused == 3 and panel._sep_anchors_read_position is False
    panel._sep_anchors_read_position = True              # the user had read past it before
    _open(panel, "B")
    assert panel._sep_anchors_read_position is True


def test_a_stalled_database_gets_one_reader_and_only_the_newest_request(jobs, monkeypatch):
    """Fifty clicks while the first read is stuck: one thread, and the answer is
    the newest click's."""
    threads, answers = [], []
    monkeypatch.setattr(message_locate.threading, "Thread",
                        lambda target, daemon, name=None: threads.append(target)
                        or SimpleNamespace(start=lambda: None))
    panel = _Panel([_m("Z")])
    panel.main_window.stored = {f"OLD{i}": _m(f"OLD{i}") for i in range(50)}
    for i in range(50):
        panel.locate_message_row(JID, f"OLD{i}", lambda: True,
                                 lambda idx, failed, i=i: answers.append((i, idx)))
    assert len(threads) == 1
    threads[0]()                                         # the reader gets to run
    jobs()
    assert answers == [(49, 0)] and panel.rows[0]["key"]["id"] == "OLD49"
    assert panel._locate_running is False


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


@pytest.mark.parametrize("change", ["typing", "moving in the list"])
def test_typing_or_moving_in_the_same_control_keeps_the_keyboard_there(jobs, change):
    panel = _Panel([_m("Y"), _m("Z")])
    panel.main_window.stored = {"OLD": _m("OLD")}
    panel.focus_owner = panel.message_field if change == "typing" else panel.messages_list
    panel.messages_list.focused = 1
    _open(panel, "OLD")
    if change == "typing":
        panel.text += "x"
    else:
        panel.messages_list.focused = 0
    before = panel.messages_list.focused
    jobs()
    assert panel.messages_list.focused == before and panel.generic == 0


@pytest.mark.parametrize("field", ["_shutting_down", "isDeleted"])
def test_a_closing_app_or_a_deleted_message_is_never_focused(jobs, field):
    panel = _Panel([_m("Z")])
    panel.main_window.stored = {"OLD": _m("OLD") | {"isDeleted": field == "isDeleted"}}
    _open(panel, "OLD")
    panel.main_window._shutting_down = field == "_shutting_down"
    jobs()
    assert panel.messages_list.focused is None
    assert panel.generic == (1 if field == "isDeleted" else 0)


# -- every step between the notification and the panel ------------------------

def _windows_toast(monkeypatch, *, locked=False, interactable=False, **send):
    """What a click on the real toast asks for: the arguments of _do_open()."""
    from core import notification_manager as nm
    from tests.test_notifications import _FakeToaster, _Stub
    calls = []
    monkeypatch.setattr(nm.wx, "CallAfter", lambda fn, *a, **k: fn(*a) if fn is opened else None)
    opened = lambda *a: calls.append(a)
    toaster = _FakeToaster()
    manager = _Stub(toaster)
    manager._interactable = interactable
    manager._do_open = opened
    manager.main_window.is_chat_locked = lambda jid: locked
    manager._dispatch("t", "b", JID, **send)
    toaster.shown_toasts[0].on_activated(SimpleNamespace(arguments="", inputs={}))
    return calls


@pytest.mark.parametrize("interactable", [False, True])
def test_a_click_on_the_toast_carries_its_message(monkeypatch, interactable):
    key = {"id": "C", "remoteJid": JID}
    assert _windows_toast(monkeypatch, interactable=interactable, msg_key=key) == [(JID, key)]


@pytest.mark.parametrize("interactable", [False, True])
def test_the_toast_of_a_locked_chat_points_at_no_message(monkeypatch, interactable):
    key = {"id": "C", "remoteJid": JID}
    assert _windows_toast(monkeypatch, locked=True, interactable=interactable,
                          msg_key=key, focus_key=key) == [(JID, None)]


def test_a_reaction_goes_to_the_message_reacted_to_without_reaction_buttons(monkeypatch):
    key = {"id": "MINE", "remoteJid": JID, "fromMe": True}
    assert _windows_toast(monkeypatch, sound_event="reaction_received", focus_key=key) == [(JID, key)]


def test_the_focus_key_survives_the_queue():
    from core.notification_manager import NotificationManager
    from tests.test_reaction_notification_sound import manager
    key, seen = {"id": "MINE"}, []
    stub = manager()
    NotificationManager.send(stub, "Name", "Reaction", JID, sound_event="reaction_received", focus_key=key)
    stub._dispatch = lambda *a, **k: seen.append(k)
    stub._coalesce_pending = lambda item: (item, 0)
    NotificationManager._handle_item(stub, stub._queue.get_nowait())
    assert seen == [{"sound_event": "reaction_received", "focus_key": key}]


def _mac(names, **extra):
    """Functions of the Mac notifier run without PyObjC (no Apple API is called)."""
    import ast, json, logging, time
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "macos/winzapp_mac/notify_mac.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    space = {"json": json, "logging": logging, "time": time, "_plain_actions": {},
             "CAT_PLAIN": "plain", "CAT_INTERACTIVE": "interactive", **extra}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(path), "exec"), space)
    return space


@pytest.mark.parametrize("locked, sent, expected", [
    (False, {"msg_key": {"id": "C"}}, {"id": "C"}),
    (False, {"sound_event": "reaction_received", "focus_key": {"id": "MINE"}}, {"id": "MINE"}),
    (True, {"msg_key": {"id": "C"}, "focus_key": {"id": "C"}}, None),
])
def test_a_click_on_the_mac_carries_its_message_too(monkeypatch, locked, sent, expected):
    from unittest.mock import Mock
    from tests.test_reaction_notification_sound import manager
    stub, center, framework, opened = manager(), Mock(), Mock(), []
    stub._do_open = lambda *a: opened.append(a)
    stub.main_window.is_chat_locked = lambda jid: False
    space = _mac({"_dispatch", "_handle"}, _managers=[stub], _un=lambda: framework,
                 _ensure_center=lambda mgr: center,
                 wx=SimpleNamespace(CallAfter=lambda fn, *a: fn(*a) if fn is stub._do_open else None))
    if locked:
        # A reaction of a locked chat shows nothing; a message shows the count only.
        stub.main_window.is_chat_locked = lambda jid: True
    space["_dispatch"](stub, "Name", "text", JID, **sent)
    content = framework.UNMutableNotificationContent.alloc().init()
    info = content.setUserInfo_.call_args.args[0]
    response = Mock()
    response.notification().request().content().userInfo.return_value = info
    response.actionIdentifier.return_value = "open"
    framework.UNNotificationDefaultActionIdentifier = "open"
    space["_handle"](response)
    assert opened == [(JID, expected)]


def _chat_list_window(monkeypatch, **extra):
    from unittest.mock import Mock
    import main_window.chat_list as module
    monkeypatch.setattr(module, "hide_side_panels", lambda w: None)
    fields = dict(_window_hidden=False, conversations_panel=Mock(), archived_conversations_panel=Mock(),
                  locked_conversations_panel=Mock(), status_panel=Mock(), content_panel=Mock(),
                  is_chat_locked=lambda j: False, is_chat_archived=lambda j: False)
    return SimpleNamespace(**(fields | extra))


def test_an_archived_chat_opens_on_the_message(monkeypatch):
    from main_window.chat_list import ChatListMixin
    chat = {"remoteJid": "x@g.us"}
    mw = _chat_list_window(monkeypatch, is_chat_archived=lambda j: True)
    mw.archived_conversations_panel.chats_list = [chat]
    ChatListMixin.navigate_to_conversation_jid(mw, "x@g.us", "", "C")
    assert mw.conversations_panel.navigate_to_conversation.call_args.args == (chat,)
    assert mw.conversations_panel.navigate_to_conversation.call_args.kwargs["focus_message_id"] == "C"


def test_a_chat_with_no_row_opens_on_the_message(monkeypatch):
    from main_window.chat_list import ChatListMixin
    chat = {"remoteJid": "x@g.us"}
    mw = _chat_list_window(monkeypatch, _chat_for_private_conversation=lambda jid, name: chat)
    mw.conversations_panel.navigate_to_jid.return_value = False
    ChatListMixin.navigate_to_conversation_jid(mw, "x@g.us", "", "C")
    mw.conversations_panel.navigate_to_conversation.assert_called_once_with(chat, focus_message_id="C")


def test_the_chat_list_hands_the_message_on():
    from unittest.mock import Mock
    from ui.conversation_panel.list_refresh import ListRefreshMixin
    chat = {"remoteJid": JID}
    panel = Mock(chats_list=[chat])
    panel.search_field.GetValue.return_value = ""
    assert ListRefreshMixin.navigate_to_jid(panel, JID, focus_message_id="C") is True
    panel.navigate_to_conversation.assert_called_once_with(chat, focus_message_id="C")
