"""The virtual buffer's window side (main_window/virtual_buffer.py).

The mixin runs on a plain stub: the lists are recorders with the few
wx.ListCtrl calls it makes, the hotkey manager is replaced, and speech is
collected instead of spoken. The resync test uses a real list in a hidden
frame. No key is registered.
"""

import pytest
import wx

import main_window.virtual_buffer as window
from core import virtual_buffer as vb
from main_window.virtual_buffer import VirtualBufferMixin
from main_window.virtual_buffer_accounts import VirtualBufferAccountsMixin

_EN = {
    "virtual_buffer_chats": "Chats",
    "virtual_buffer_messages": "Messages",
    "virtual_buffer_count_one": "{buffer}, 1 item",
    "virtual_buffer_count_many": "{buffer}, {count} items",
    "virtual_buffer_top": "Top",
    "virtual_buffer_bottom": "Bottom",
    "virtual_buffer_loading": "Loading older messages",
    "virtual_buffer_moved": "{buffer} moved to position {position} of {total}",
    "virtual_buffer_already_first": "{buffer} is already first",
    "virtual_buffer_already_last": "{buffer} is already last",
    "virtual_buffer_already_at": "{buffer} is already at position {position} of {total}",
}


class _I18n:
    def t(self, key):
        return _EN[key]


class _Speech:
    def __init__(self):
        self.said = []
        self.options = []

    def output(self, text, **options):
        self.said.append(text)
        self.options.append(options)


class _List:
    """The calls the mixin makes on a wx.ListCtrl."""

    def __init__(self, texts, focused=-1, on_focus=None):
        self.texts = list(texts)
        self.focused = focused
        self.selected = None
        self.on_focus = on_focus
        self.focus_calls = []
        self.shown = True

    def IsShown(self):
        return self.shown

    def GetItemCount(self):
        return len(self.texts)

    def GetItemText(self, row, col=0):
        return self.texts[row]

    def GetFocusedItem(self):
        return self.focused

    def Focus(self, row):
        self.focus_calls.append(row)
        self.focused = row
        if self.on_focus:
            self.on_focus(row)

    def Select(self, row, select=True):
        self.selected = row

    def EnsureVisible(self, row):
        pass

    def SetFocus(self):  # pragma: no cover - the buffer must never call it
        raise AssertionError("the buffer took the keyboard focus")


class _ListBox(_List):
    """Stands in for CompatListBoxMessagesCtrl: a change from code is silent."""


def _chat(name):
    return {"remoteJid": f"{name}@s.whatsapp.net", "name": name}


def _msg(text, **extra):
    return {"key": {"id": text}, "text": text, **extra}


class _Panel:
    def __init__(self, chats=("Ana", "Bia", "Caio"), messages=("m1", "m2", "m3"),
                 open_chat="Ana", chat_focus=0, message_focus=None, list_box=False):
        self.chats_list = [_chat(c) for c in chats]
        self.conversations_list = _List(
            [f"{c}, 1 unread" if c == "Bia" else c for c in chats], focused=chat_focus)
        self.conversation = _chat(open_chat) if open_chat else None
        self._sorted_messages = [_msg(m) for m in messages]
        self.older = []          # what the next history page brings
        self.server_pending = False
        self._is_loading_more = False
        self._reached_server_start = {}
        self._messages_offset = 0
        self.opened = []
        self.origins = []
        self.focus_events = []
        self.select_events = []
        self.shown = True
        self.panels_shown = []
        cls = _ListBox if list_box else _List
        focus = len(messages) - 1 if message_focus is None else message_focus
        self.messages_list = cls(
            list(messages), focused=focus,
            on_focus=None if list_box else self._list_focus_event)

    # The classic list fires EVT_LIST_ITEM_FOCUSED for a move made from code.
    def _list_focus_event(self, row):
        self._on_message_focused(_Event(row))

    def _on_message_focused(self, event):
        self.focus_events.append(event.GetIndex())
        if event.GetIndex() == 0 and not self._is_loading_more:
            self._load_older_messages()

    def on_message_selected(self, event):
        self.select_events.append(event.GetIndex())

    def _render_message_line(self, msg, index=None, total=None):
        return msg["text"]

    def _load_older_messages(self):
        if self.older:
            n = len(self.older)
            self._sorted_messages = [_msg(m) for m in self.older] + self._sorted_messages
            self.messages_list.texts = [m["text"] for m in self._sorted_messages]
            self.older = []
            self.messages_list.focused = n   # the same message, moved down
        elif self.server_pending:
            self._is_loading_more = True

    def _load_more_messages(self):
        self._messages_offset = 0
        self._load_older_messages()

    def IsShown(self):
        return self.shown

    def show_chat_panel(self, shown, *, focus=True):
        self.panels_shown.append((shown, focus))
        self.shown = self.conversations_list.shown = True

    def navigate_to_conversation(self, chat, *, origin=None, take_focus=True):
        self.opened.append((chat["name"], take_focus))
        self.origins.append(origin)
        self.conversation = chat
        self._sorted_messages = [_msg(f"{chat['name']} says hi")]
        self.messages_list.texts = [f"{chat['name']} says hi"]
        self.messages_list.focused = 0


class _Event:
    def __init__(self, row):
        self.row = row

    def GetIndex(self):
        return self.row


class _Window(VirtualBufferMixin, VirtualBufferAccountsMixin):
    def __init__(self, panel=None, enabled=True, order=None, keys=None):
        self.conversations_panel = panel or _Panel()
        self.i18n = _I18n()
        self.speak_output = _Speech()
        self.saved = 0
        general = {}
        for action, key in (keys or {}).items():
            general[vb.hotkey_setting_key(action)] = {"vk": key[0], "mod": key[1]}
        self.settings = {
            "general": general,
            "accessibility": {
                "virtual_buffer_enabled": enabled,
                "virtual_buffer_order": list(order or vb.DEFAULT_ORDER),
            },
        }

    def _schedule_save_settings(self, delay=2.0):
        self.save_settings()  # written later, same outcome

    def save_settings(self):
        self.saved += 1

    @property
    def said(self):
        return self.speak_output.said


class _Manager:
    created = []

    def __init__(self, vk, mod, callback, *, retry_seconds=None):
        self.key = (vk, mod)
        self.callback = callback
        self.stopped = False
        self.waited = False
        _Manager.created.append(self)

    def stop(self, wait=False):
        self.stopped = True
        self.waited = wait


@pytest.fixture(autouse=True)
def _no_real_windows(monkeypatch):
    _Manager.created = []
    monkeypatch.setattr(window, "_HotkeyManager", _Manager)
    monkeypatch.setattr(window, "CompatListBoxMessagesCtrl", _ListBox)
    monkeypatch.setattr(window, "own_process_has_foreground", lambda: False)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))


def test_while_hidden_chat_keys_track_a_resync_and_open_the_announced_chat(wx_app):
    from main_window.chat_list import ChatListMixin
    from tests.conftest import hidden_frame

    class Window(_Window, ChatListMixin):
        def _build_chat_item_text(self, chat, name):
            return name

    frame = hidden_frame()
    try:
        w = Window(_Panel(open_chat=None))
        w.IsShown = frame.IsShown
        w._allow_ui_focus_changes = lambda: False
        w._search_normalization_mode = lambda: "off"
        w._update_title = lambda: None
        w.chats = {}
        panel = w.conversations_panel
        panel.search_field = wx.TextCtrl(frame)
        lst = panel.conversations_list = wx.ListCtrl(frame, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        lst.InsertColumn(0, "Chats")

        def sync(*names):
            w._apply_chat_lists([_chat(n) for n in names], list(names), [], [], [], [])

        sync("Ana", "Bia")
        w.add_chats_to_ui()
        lst.Focus(0)
        sync("Bia", "Ana")
        assert w.refresh_chat_row_text(_chat("Ana")["remoteJid"])
        assert [w._virtual_buffer_item_text("chats", i) for i in range(2)] == ["Bia", "Ana"]
        w._on_virtual_buffer_key("previous_chat")
        assert w.said[-1] == "Bia"
        w._on_virtual_buffer_key("next_item")
        assert panel.opened == [("Bia", False)]

        sync("Bia", "Ana", "Caio")
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("next_chat")
        assert w.said[-1] == "Caio"
    finally:
        frame.Destroy()


# ── Keys ─────────────────────────────────────────────────────────────────────

class TestKeys:
    def test_nothing_is_registered_while_the_setting_is_off(self):
        w = _Window(enabled=False, keys={"next_buffer": (0x27, 3)})
        w._sync_virtual_buffer_hotkeys()
        assert _Manager.created == []

    def test_an_unbound_key_is_never_registered(self):
        w = _Window(keys={"next_buffer": (0x27, 3)})
        w._sync_virtual_buffer_hotkeys()
        assert [m.key for m in _Manager.created] == [(0x27, 3)]
        assert set(w._virtual_buffer_hotkey_managers) == {"next_buffer"}

    def test_turning_the_setting_off_releases_every_key(self):
        w = _Window(keys={"next_buffer": (0x27, 3), "next_item": (0x28, 3)})
        w._sync_virtual_buffer_hotkeys()
        w.settings["accessibility"]["virtual_buffer_enabled"] = False
        w._sync_virtual_buffer_hotkeys()
        assert all(m.stopped for m in _Manager.created)
        assert w._virtual_buffer_hotkey_managers == {}

    def test_shutdown_releases_every_key(self):
        w = _Window(keys={"next_buffer": (0x27, 3)})
        w._sync_virtual_buffer_hotkeys()
        w._release_virtual_buffer_hotkeys()
        assert _Manager.created[0].stopped

    def test_a_pressed_key_runs_its_action(self):
        w = _Window(keys={"next_buffer": (0x27, 3)})
        w._sync_virtual_buffer_hotkeys()
        _Manager.created[0].callback()
        assert w.said == ["Messages, 3 items. m3"]

    def test_buffer_key_restarts_the_away_timer_in_the_background(self):
        from core.away_mode import AwayTracker

        now = 0
        tracker = AwayTracker(clock=lambda: now)
        w = _Window(keys={"next_item": (0x28, 3)})
        w._away_interaction = tracker.touch
        w._sync_virtual_buffer_hotkeys()
        now = 90
        _Manager.created[0].callback()
        now = 120
        assert tracker.update(enabled=True, minutes=2) is None
        now = 210
        assert tracker.update(enabled=True, minutes=2) == "away"

    def test_a_key_pressed_after_the_setting_went_off_does_nothing(self):
        w = _Window()
        w.settings["accessibility"]["virtual_buffer_enabled"] = False
        w._on_virtual_buffer_key("next_buffer")
        assert w.said == []

    def test_a_failing_action_is_logged_not_raised(self, caplog):
        w = _Window()
        w.conversations_panel = None
        w._on_virtual_buffer_key("next_item")
        assert "the next_item key failed" in caplog.text

    def test_speech_reaches_the_screen_reader_from_the_background(self):
        w = _Window()
        w._on_virtual_buffer_key("next_item")
        assert w.speak_output.options[-1] == {"interrupt": True, "even_in_background": True}


# ── Switching buffers ────────────────────────────────────────────────────────

class TestSwitching:
    def test_one_account_has_only_the_messages_buffer(self):
        w = _Window()
        assert w._virtual_buffer_order() == ["messages"]
        assert w._virtual_buffer_active_id() == "messages"

    def test_next_buffer_says_its_name_count_and_current_item(self):
        w = _Window()
        w._on_virtual_buffer_key("next_buffer")
        assert w.said == ["Messages, 3 items. m3"]

    def test_a_saved_order_with_the_old_chats_buffer_still_works(self):
        w = _Window(order=["chats", "messages", "accounts"])
        w._on_virtual_buffer_key("previous_buffer")
        assert w.said == ["Messages, 3 items. m3"]

    def test_the_no_messages_row_is_not_an_item(self):
        panel = _Panel(messages=("No messages",))
        panel._sorted_messages = [{"_type": "empty_placeholder", "text": "No messages"}]
        w = _Window(panel)
        w._on_virtual_buffer_key("next_buffer")
        assert w.said == ["Messages, 0 items"]

    def test_the_keys_never_take_the_keyboard_focus(self):
        # _List.SetFocus raises: reaching the end is the proof.
        w = _Window(_Panel(chat_focus=-1))
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("next_buffer")
        w._on_virtual_buffer_key("next_item")


# ── Previous / Next chat ─────────────────────────────────────────────────────

class TestChats:
    def test_next_and_previous_move_the_chat_list_and_say_the_row(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("previous_chat")
        assert w.said == ["Bia, 1 unread", "Caio", "Bia, 1 unread"]
        assert panel.conversations_list.focused == 1
        assert panel.conversations_list.selected == 1

    def test_skimming_past_chats_opens_none_of_them(self):
        # Opening marks a chat read: only the one the user goes into is.
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("next_chat")
        assert panel.opened == []
        assert panel.conversation["name"] == "Ana"

    def test_the_first_key_on_the_messages_opens_the_chosen_chat(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("next_item")
        # A main-list chat, focus left alone; then the key does its own work.
        assert panel.opened == [("Bia", False)]
        assert panel.origins == ["main"]
        assert w.said[-1] == "Bottom. Bia says hi"
        w._on_virtual_buffer_key("previous_item")
        assert panel.opened == [("Bia", False)]

    def test_sending_goes_to_the_chosen_chat(self, monkeypatch):
        panel = _Panel()
        w = _Window(panel)
        sent_to = []
        w._virtual_buffer_compose = lambda action: sent_to.append(panel.conversation["name"])
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("send_message")
        assert sent_to == ["Bia"]

    def test_landing_on_messages_opens_the_chosen_chat(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("next_buffer")
        assert panel.opened == [("Bia", False)]
        assert w.said[-1] == "Messages, 1 item. Bia says hi"

    def test_back_on_the_open_chat_nothing_is_reopened(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("previous_chat")
        w._on_virtual_buffer_key("next_item")
        assert panel.opened == []

    def test_a_chat_opened_in_the_window_meanwhile_wins(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")                         # Bia
        panel.navigate_to_conversation(panel.chats_list[2])           # Caio, by hand
        w._on_virtual_buffer_key("next_item")
        assert [name for name, _ in panel.opened] == ["Caio"]

    def test_a_recording_keeps_its_chat_open(self):
        panel = _Panel()
        w = _Window(panel)
        voice = []
        w._virtual_buffer_voice = voice.append
        w._on_virtual_buffer_key("next_chat")
        panel._is_recording = True
        w._on_virtual_buffer_key("start_recording")
        w._on_virtual_buffer_key("send_voice")
        assert panel.opened == []
        assert voice == ["start_recording", "send_voice"]
        panel._is_recording = False
        w._on_virtual_buffer_key("start_recording")                   # the next one goes to Bia
        assert panel.opened == [("Bia", False)]

    def test_an_open_composer_keeps_its_chat_open(self):
        panel = _Panel()
        w = _Window(panel)
        w._virtual_buffer_compose = lambda action: None
        w._on_virtual_buffer_key("next_chat")
        w._virtual_buffer_dialog = object()
        w._on_virtual_buffer_key("send_message")                      # refocuses the composer
        assert panel.opened == []

    def test_a_chat_that_left_the_list_is_not_opened(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        del panel.chats_list[1]          # archived meanwhile
        w._on_virtual_buffer_key("next_item")
        assert panel.opened == []

    def test_the_chat_list_keeps_its_place_while_reading_messages(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("next_item")
        w._on_virtual_buffer_key("next_chat")
        assert w.said[-1] == "Caio"

    def test_the_ends_say_top_and_bottom_without_wrapping(self):
        panel = _Panel(chat_focus=2, open_chat="Caio")
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        panel.conversations_list.focused = 0
        w._on_virtual_buffer_key("previous_chat")
        assert w.said == ["Bottom. Caio", "Top. Ana"]
        assert panel.conversations_list.focus_calls == []

    def test_with_no_row_focused_it_steps_from_the_open_chat(self):
        panel = _Panel(chat_focus=-1, open_chat="Bia")
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        assert w.said == ["Caio"]

    def test_with_no_row_focused_and_nothing_open_it_starts_at_the_first(self):
        panel = _Panel(chat_focus=-1, open_chat=None, messages=())
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        assert w.said == ["Ana"]

    def test_an_empty_chat_list_says_zero_items(self):
        panel = _Panel(chats=(), chat_focus=-1, open_chat=None, messages=())
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        assert w.said == ["Chats, 0 items"]



class TestWindowInFront:
    """With the main window in front a chat key opens the chat the way the
    list's Enter does; from another program the chat is reopened that way
    when the window comes back."""

    @pytest.fixture(autouse=True)
    def _call_after_now(self, monkeypatch):
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **k: fn(*a, **k))
        self.monkeypatch = monkeypatch

    def _front(self, panel=None):
        w = _Window(panel or _Panel())
        w._main_window_active = True
        self.monkeypatch.setattr(window, "own_process_has_foreground", lambda: True)
        return w

    def _come_back(self, w):
        w._main_window_active = True
        self.monkeypatch.setattr(window, "own_process_has_foreground", lambda: True)
        w._virtual_buffer_came_forward()

    def test_in_front_a_chat_key_opens_the_chat_taking_focus(self):
        panel = _Panel()
        w = self._front(panel)
        w._on_virtual_buffer_key("next_chat")
        assert panel.opened == [("Bia", True)]
        assert panel.origins == ["main"]
        assert w.said == ["Bia, 1 unread"]

    def test_in_front_the_open_chat_is_opened_again(self):
        panel = _Panel(chat_focus=2, open_chat="Caio")
        w = self._front(panel)
        w._on_virtual_buffer_key("next_chat")                         # stays: bottom
        assert panel.opened == [("Caio", True)]
        assert w.said == ["Bottom. Caio"]

    def test_in_front_the_row_is_said_even_from_the_chat_list(self, monkeypatch):
        # Focus leaves the list for the chat, so the screen reader won't.
        panel = _Panel()
        w = self._front(panel)
        monkeypatch.setattr(wx.Window, "FindFocus",
                            staticmethod(lambda: panel.conversations_list))
        w._on_virtual_buffer_key("next_chat")
        assert w.said == ["Bia, 1 unread"]

    def test_with_another_program_in_the_foreground_the_chat_is_only_chosen(self):
        # Windows+D does not always tell the window it stopped being active.
        panel = _Panel()
        w = self._front(panel)
        self.monkeypatch.setattr(window, "own_process_has_foreground", lambda: False)
        w._on_virtual_buffer_key("next_chat")
        assert panel.opened == []
        self._come_back(w)
        assert panel.opened == [("Bia", True)]

    def test_in_front_from_another_panel_the_chats_come_back_first(self):
        # Status, Calls, the archived or locked list on screen: as Alt+1.
        panel = _Panel()
        panel.shown = False
        w = self._front(panel)
        locked = []
        w.lock_chat_vault = lambda **kw: locked.append(kw)
        w._on_virtual_buffer_key("next_chat")
        assert locked == [{"silent": True, "show_conversations": False}]
        assert panel.panels_shown == [("main", False)]
        assert panel.opened == [("Bia", True)]

    def test_in_front_on_the_chat_list_no_panel_is_switched(self):
        panel = _Panel()
        w = self._front(panel)
        w.lock_chat_vault = lambda **kw: pytest.fail("vault locked")
        w._on_virtual_buffer_key("next_chat")
        assert panel.panels_shown == []

    def test_hidden_in_the_tray_the_chat_is_only_chosen(self):
        panel = _Panel()
        w = self._front(panel)
        w._window_hidden = True
        w._on_virtual_buffer_key("next_chat")
        assert panel.opened == []

    def test_in_front_a_recording_keeps_its_chat_open(self):
        panel = _Panel()
        w = self._front(panel)
        panel._is_recording = True
        w._on_virtual_buffer_key("next_chat")
        assert panel.opened == []

    def test_coming_back_opens_the_chosen_chat_taking_focus(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        self._come_back(w)
        assert panel.opened == [("Bia", True)]
        self._come_back(w)                              # only once
        assert panel.opened == [("Bia", True)]

    def test_coming_back_reopens_a_chat_the_buffer_already_opened(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("next_item")                         # opened, focus left alone
        self._come_back(w)
        assert panel.opened == [("Bia", False), ("Bia", True)]

    def test_coming_back_after_skimming_back_to_the_open_chat_reopens_it(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("previous_chat")                     # Ana, already open
        self._come_back(w)
        assert panel.opened == [("Ana", True)]

    def test_a_chat_opened_on_the_way_back_wins(self):
        # A notification click opens its chat as it brings the window up.
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")                         # Bia
        panel.navigate_to_conversation(panel.chats_list[2])           # Caio
        self._come_back(w)
        assert [name for name, _ in panel.opened] == ["Caio"]

    def test_a_chat_opened_after_the_buffer_opened_one_wins(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("next_item")                         # Bia
        panel.navigate_to_conversation(panel.chats_list[2])           # Caio
        self._come_back(w)
        assert [name for name, _ in panel.opened] == ["Bia", "Caio"]

    def test_a_notification_click_opens_its_chat_not_the_chosen_one(self):
        # _do_open forgets the chat keys, then restore_window() brings the
        # window up (its activation runs first), then its chat is opened.
        from core.notification_manager import NotificationManager
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")                         # Bia, from outside
        w.restore_window = lambda: self._come_back(w)
        w.navigate_to_conversation_jid = (
            lambda jid: panel.navigate_to_conversation(
                next(c for c in panel.chats_list if c["remoteJid"] == jid)))
        manager = NotificationManager.__new__(NotificationManager)
        manager.main_window = w
        NotificationManager._do_open(manager, panel.chats_list[0]["remoteJid"])
        assert panel.opened == [("Ana", True)]                       # the toast's, only
        w._on_virtual_buffer_key("next_item")
        assert panel.opened == [("Ana", True)]                       # Bia stays unopened

    def test_opening_a_chat_by_its_jid_forgets_the_chat_keys(self):
        # A participant list or a link opens its chat the same way.
        from main_window.chat_list import ChatListMixin

        class _Stub:  # no chats panel: stops right after forgetting
            _window_hidden = False
            _virtual_buffer_forget_chat_keys = VirtualBufferMixin._virtual_buffer_forget_chat_keys

        w = _Stub()
        w._virtual_buffer_return_chat = "bia"
        w._virtual_buffer_chosen_chat = ("bia", "ana")
        ChatListMixin.navigate_to_conversation_jid(w, "x@s.whatsapp.net")
        assert w._virtual_buffer_return_chat is None
        assert w._virtual_buffer_chosen_chat is None

    def test_a_dialog_in_front_on_the_way_back_waits_for_the_next_return(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._main_window_active = False                                 # a dialog took it
        w._virtual_buffer_came_forward()
        assert panel.opened == []
        self._come_back(w)
        assert panel.opened == [("Bia", True)]

    def test_a_ringing_call_on_the_way_back_keeps_the_answer_button(self):
        # And drops the reopen: a return minutes later, after the call,
        # must not pull the user away from wherever they went.
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w.incoming_call_bar = _List([])
        self._come_back(w)
        assert panel.opened == []
        w.incoming_call_bar.shown = False
        self._come_back(w)
        assert panel.opened == []

    def test_coming_back_without_chat_keys_opens_nothing(self):
        panel = _Panel()
        w = _Window(panel)
        self._come_back(w)
        assert panel.opened == []

    def test_chat_keys_in_front_leave_nothing_for_the_next_return(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")                         # from outside
        self._front()
        w._main_window_active = True
        w._on_virtual_buffer_key("next_chat")                         # Caio, in front
        self._come_back(w)
        assert panel.opened == [("Caio", True)]

    def test_a_recording_on_the_way_back_drops_the_reopen(self):
        panel = _Panel()
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        panel._is_recording = True
        self._come_back(w)
        assert panel.opened == []
        panel._is_recording = False
        self._come_back(w)
        assert panel.opened == []

    @pytest.mark.parametrize("active, calls", [(True, 1), (False, 0)])
    def test_the_window_coming_forward_asks_for_the_chat(self, active, calls):
        from main_window.window_lifecycle import WindowLifecycleMixin
        came = []

        class _Frame:
            background_mode = True
            _set_bookmark_zero_hotkey = staticmethod(lambda active: None)
            _pull_shared_shortcuts = staticmethod(lambda: None)
            _retry_pending_language_switch = staticmethod(lambda: None)
            _virtual_buffer_came_forward = staticmethod(lambda: came.append(1))

        class _Activate:
            def GetActive(self):
                return active

            def Skip(self):
                pass

        WindowLifecycleMixin._on_window_activate(_Frame(), _Activate())
        assert len(came) == calls


# ── Items ────────────────────────────────────────────────────────────────────

class TestItems:
    def test_next_and_previous_move_the_list_and_say_the_row(self):
        panel = _Panel(message_focus=1)
        w = _Window(panel)
        w._on_virtual_buffer_key("next_item")
        w._on_virtual_buffer_key("previous_item")
        assert w.said == ["m3", "m2"]
        assert panel.messages_list.focused == 1
        assert panel.messages_list.selected == 1

    def test_next_on_the_last_item_says_bottom_and_stays(self):
        panel = _Panel(message_focus=2)
        w = _Window(panel)
        w._on_virtual_buffer_key("next_item")
        assert w.said == ["Bottom. m3"]
        assert panel.messages_list.focus_calls == []

    def test_first_and_last(self):
        panel = _Panel(message_focus=1)
        panel._reached_server_start = {"Ana@s.whatsapp.net": True}
        w = _Window(panel)
        w._on_virtual_buffer_key("last_item")
        w._on_virtual_buffer_key("first_item")
        assert w.said == ["m3", "m1"]

    def test_last_already_there_says_the_edge(self):
        panel = _Panel(message_focus=2)
        w = _Window(panel)
        w._on_virtual_buffer_key("last_item")
        assert w.said == ["Bottom. m3"]

    def test_an_unmoved_edge_press_in_the_focused_list_still_reads_the_item(self, monkeypatch):
        panel = _Panel(message_focus=2)
        w = _Window(panel)
        monkeypatch.setattr(window, "own_process_has_foreground", lambda: True)
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: panel.messages_list))
        w._on_virtual_buffer_key("next_item")
        w._on_virtual_buffer_key("previous_item")
        # Unmoved, the screen reader reads nothing: the item goes with the edge.
        assert w.said == ["Bottom. m3"]

    def test_the_other_list_focused_still_speaks(self, monkeypatch):
        panel = _Panel(message_focus=1)
        w = _Window(panel)
        monkeypatch.setattr(window, "own_process_has_foreground", lambda: True)
        monkeypatch.setattr(wx.Window, "FindFocus",
                            staticmethod(lambda: panel.conversations_list))
        w._on_virtual_buffer_key("next_item")
        assert w.said == ["m3"]

    def test_the_message_buffer_reads_the_full_message(self):
        panel = _Panel(message_focus=0)
        panel._sorted_messages[1]["text"] = "x" * 600
        w = _Window(panel)
        w._virtual_buffer_active = "messages"
        w._on_virtual_buffer_key("next_item")
        assert w.said == ["x" * 600]

    def test_the_list_box_mode_runs_the_lists_own_handlers(self):
        panel = _Panel(message_focus=2, list_box=True)
        w = _Window(panel)
        w._virtual_buffer_active = "messages"
        w._on_virtual_buffer_key("previous_item")
        assert panel.select_events == [1]
        assert panel.focus_events == [1]
        assert w.said == ["m2"]

    def test_an_empty_list_says_zero_items(self):
        panel = _Panel(open_chat=None, messages=())
        w = _Window(panel)
        w._virtual_buffer_active = "messages"
        w._on_virtual_buffer_key("next_item")
        assert w.said == ["Messages, 0 items"]


class TestOlderHistory:
    def _at_top(self, **panel_args):
        panel = _Panel(message_focus=0, **panel_args)
        w = _Window(panel)
        w._virtual_buffer_active = "messages"
        return w, panel

    def test_previous_on_the_first_message_loads_older_ones_and_reads_the_next(self):
        w, panel = self._at_top()
        panel.older = ["o1", "o2"]
        w._on_virtual_buffer_key("previous_item")
        assert w.said == ["o2"]

    def test_reaching_row_0_loads_a_page_and_reads_the_same_message(self):
        panel = _Panel(message_focus=1)
        panel.older = ["o1"]
        w = _Window(panel)
        w._virtual_buffer_active = "messages"
        w._on_virtual_buffer_key("previous_item")
        assert w.said == ["m1"]
        assert panel.messages_list.selected == 1   # where m1 went, not the row added
        w._on_virtual_buffer_key("previous_item")
        assert w.said[-1] == "o1"

    def test_a_server_request_on_its_way_is_said(self):
        w, panel = self._at_top()
        panel.server_pending = True
        w._on_virtual_buffer_key("previous_item")
        w._on_virtual_buffer_key("previous_item")
        assert w.said == ["Loading older messages", "Loading older messages"]
        assert panel.messages_list.focused == 0

    def test_top_only_at_the_real_beginning(self):
        w, panel = self._at_top()
        panel._reached_server_start = {"Ana@s.whatsapp.net": True}
        w._on_virtual_buffer_key("previous_item")
        assert w.said == ["Top. m1"]

    def test_nothing_older_anywhere_is_the_top(self):
        w, panel = self._at_top()
        w._on_virtual_buffer_key("previous_item")
        assert w.said == ["Top. m1"]

    def test_a_window_held_in_memory_is_loaded_first(self):
        w, panel = self._at_top()
        panel._reached_server_start = {"Ana@s.whatsapp.net": True}
        panel._messages_offset = 40
        panel.older = ["o1"]
        w._on_virtual_buffer_key("previous_item")
        assert w.said == ["o1"]

    def test_first_item_on_the_first_message_is_top_at_the_real_beginning(self):
        w, panel = self._at_top()
        panel._reached_server_start = {"Ana@s.whatsapp.net": True}
        w._on_virtual_buffer_key("first_item")
        assert w.said == ["Top. m1"]

    def test_first_item_with_older_history_reads_the_item_and_loads_nothing(self):
        w, panel = self._at_top()
        panel.older = ["o1"]
        w._on_virtual_buffer_key("first_item")
        assert w.said == ["m1"]
        assert panel.older == ["o1"]
        assert panel.messages_list.focused == 0


# ── Reordering ───────────────────────────────────────────────────────────────

class TestReordering:
    def test_moving_saves_the_order_and_says_the_position(self):
        w = _Window(order=["messages", "accounts"])
        w._virtual_buffer_account_items = [("a" * 32, "Alice"), ("b" * 32, "Bob")]
        w._virtual_buffer_refresh_accounts = lambda: None
        w._on_virtual_buffer_key("move_later")
        assert w.said == ["Messages moved to position 2 of 2"]
        assert w.settings["accessibility"]["virtual_buffer_order"] == ["accounts", "messages"]
        assert w.saved == 1

    def test_the_only_buffer_is_already_first_and_saves_nothing(self):
        w = _Window()
        w._on_virtual_buffer_key("move_later")
        assert w.said == ["Messages is already first"]
        assert w.saved == 0
