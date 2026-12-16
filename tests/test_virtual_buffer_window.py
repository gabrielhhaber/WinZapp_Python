"""The virtual buffer's window side (main_window/virtual_buffer.py).

The mixin runs on a plain stub: the lists are recorders with the few
wx.ListCtrl calls it makes, the hotkey manager is replaced, and speech is
collected instead of spoken. The resync test uses a real list in a hidden
frame. No key is registered.
"""

import pytest
import wx

import main_window.virtual_buffer as window
import main_window.virtual_buffer_chats as chats_window
from core import virtual_buffer as vb
from main_window.virtual_buffer import VirtualBufferMixin
from main_window.virtual_buffer_accounts import VirtualBufferAccountsMixin
from main_window.virtual_buffer_chats import VirtualBufferChatsMixin

_EN = {
    "virtual_buffer_no_chats": "No chats",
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


class _Window(VirtualBufferMixin, VirtualBufferAccountsMixin, VirtualBufferChatsMixin):
    def __init__(self, panel=None, enabled=True, order=None, keys=None):
        self.conversations_panel = panel or _Panel()
        self.front = False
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

    def _normalize_jid(self, jid):
        return jid

    def IsShown(self):
        return self.front

    def IsIconized(self):
        return False

    def IsActive(self):
        return self.front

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
    monkeypatch.setattr(chats_window, "own_process_has_foreground", lambda: False)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))


def test_chat_keys_follow_the_resynced_chat_list(wx_app):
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
        sync("Bia", "Ana", "Caio")
        w._virtual_buffer_chat_step("next_chat")
        assert w.said[-1] == "Caio"
        assert panel.opened == []  # the background only chooses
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
    def test_chats_are_not_a_buffer(self):
        w = _Window()
        assert w._virtual_buffer_order() == ["messages"]
        assert w._virtual_buffer_active_id() == "messages"

    def test_a_saved_order_naming_the_old_chats_buffer_still_works(self):
        w = _Window(order=["accounts", "chats", "messages"])
        assert w._virtual_buffer_order() == ["messages"]

    def test_next_buffer_says_its_name_count_and_current_item(self):
        w = _Window()
        w._on_virtual_buffer_key("next_buffer")
        assert w.said == ["Messages, 3 items. m3"]

    def test_switching_wraps_around(self):
        w = _Window()
        w._on_virtual_buffer_key("previous_buffer")
        w._on_virtual_buffer_key("previous_buffer")
        assert w.said == ["Messages, 3 items. m3", "Messages, 3 items. m3"]

    def test_a_buffer_an_older_process_named_lands_on_messages(self):
        w = _Window()
        w._virtual_buffer_enter("chats")
        assert w.said == ["Messages, 3 items. m3"]

    def test_switching_to_messages_opens_the_chosen_chat(self):
        panel = _Panel(chat_focus=0)
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")  # background: only chosen
        assert panel.opened == []
        w._on_virtual_buffer_key("next_buffer")
        assert panel.opened == [("Bia", False)]
        # A main-list chat, even when an archived one was open alone.
        assert panel.origins == ["main"]
        assert w.said[-1] == "Messages, 1 item. Bia says hi"

    def test_with_no_chat_chosen_the_open_chat_stays(self):
        panel = _Panel(chat_focus=2)
        w = _Window(panel)
        w._on_virtual_buffer_key("next_buffer")
        assert panel.opened == []

    def test_an_empty_buffer_says_zero_items(self):
        panel = _Panel(chats=(), chat_focus=-1, open_chat=None, messages=())
        w = _Window(panel)
        w._on_virtual_buffer_key("next_buffer")
        assert w.said == ["Messages, 0 items"]

    def test_the_no_messages_row_is_not_an_item(self):
        panel = _Panel(messages=("No messages",))
        panel._sorted_messages = [{"_type": "empty_placeholder", "text": "No messages"}]
        w = _Window(panel)
        w._on_virtual_buffer_key("next_buffer")
        assert w.said == ["Messages, 0 items"]

    def test_switching_never_takes_the_keyboard_focus(self):
        # _List.SetFocus raises: reaching the end is the proof.
        w = _Window(_Panel(message_focus=-1))
        w._on_virtual_buffer_key("next_buffer")
        w._on_virtual_buffer_key("next_buffer")
        assert w.conversations_panel.messages_list.focused == 0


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

    def test_next_on_a_list_with_no_row_focused_reads_the_first(self):
        panel = _Panel(message_focus=-1)
        w = _Window(panel)
        w._on_virtual_buffer_key("next_item")
        assert w.said == ["m1"]
        assert panel.messages_list.focused == 0

    def test_first_and_last(self):
        panel = _Panel(message_focus=1)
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
        # Unmoved, the screen reader reads nothing: the item goes with the edge.
        assert w.said == ["Bottom. m3"]

    def test_the_other_list_focused_still_speaks(self, monkeypatch):
        panel = _Panel(message_focus=0)
        w = _Window(panel)
        monkeypatch.setattr(window, "own_process_has_foreground", lambda: True)
        monkeypatch.setattr(wx.Window, "FindFocus",
                            staticmethod(lambda: panel.conversations_list))
        w._on_virtual_buffer_key("next_item")
        assert w.said == ["m2"]

    def test_the_first_key_on_the_messages_opens_the_chosen_chat(self):
        panel = _Panel(chat_focus=0)
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("next_item")
        assert panel.opened == [("Bia", False)]
        assert w.said[-1] == "Bottom. Bia says hi"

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
    def test_moving_with_one_buffer_says_it_is_already_first(self):
        w = _Window()
        w._on_virtual_buffer_key("move_later")
        assert w.said == ["Messages is already first"]
        assert w.saved == 0

    def test_the_saved_order_survives_the_chats_buffer_going_away(self):
        w = _Window(order=["messages", "chats", "accounts"])
        assert w._virtual_buffer_active_id() == "messages"
        w._on_virtual_buffer_key("move_earlier")
        assert w.said == ["Messages is already first"]


# ── Previous / Next chat (issue #1214) ───────────────────────────────────────

class TestChatKeys:
    def test_in_the_background_the_key_only_chooses_the_chat(self):
        panel = _Panel(chat_focus=0)
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        assert w.said == ["Bia, 1 unread"]  # as the list shows it, unread included
        assert panel.conversations_list.focused == 1
        assert panel.opened == []
        assert w._virtual_buffer_pending_jid == "Bia@s.whatsapp.net"

    def test_there_is_no_wrap_around(self):
        panel = _Panel(chat_focus=2)
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        panel.conversations_list.focused = 0
        w._on_virtual_buffer_key("previous_chat")
        assert w.said == ["Bottom. Caio", "Top. Ana"]

    def test_no_chats_says_so(self):
        w = _Window(_Panel(chats=(), chat_focus=-1, open_chat=None, messages=()))
        w._on_virtual_buffer_key("next_chat")
        assert w.said == ["No chats"]
        assert w._virtual_buffer_pending_jid is None

    def test_with_the_window_in_front_the_chat_opens_at_once(self, monkeypatch):
        monkeypatch.setattr(chats_window, "own_process_has_foreground", lambda: True)
        panel = _Panel(chat_focus=0)
        w = _Window(panel)
        w.front = True
        w._on_virtual_buffer_key("next_chat")
        assert panel.opened == [("Bia", True)]  # the open-chat focus setting applies
        assert w._virtual_buffer_pending_jid is None
        assert w.said == ["Bia, 1 unread"]

    def test_in_front_the_chat_opens_again_even_when_it_is_open(self, monkeypatch):
        monkeypatch.setattr(chats_window, "own_process_has_foreground", lambda: True)
        panel = _Panel(chat_focus=1, open_chat="Ana")
        w = _Window(panel)
        w.front = True
        w._on_virtual_buffer_key("previous_chat")
        assert panel.opened == [("Ana", True)]

    def test_a_hidden_window_is_the_background(self, monkeypatch):
        monkeypatch.setattr(chats_window, "own_process_has_foreground", lambda: True)
        panel = _Panel(chat_focus=0)
        w = _Window(panel)
        w.front = False
        w._on_virtual_buffer_key("next_chat")
        assert panel.opened == []

    def test_the_chat_opens_without_taking_focus_on_the_first_message_key(self):
        panel = _Panel(chat_focus=0)
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("previous_chat")
        calls = []
        w._virtual_buffer_compose = calls.append
        w._on_virtual_buffer_key("reply")
        assert panel.opened == [("Bia", False)]
        assert calls == ["reply"]
        assert w._virtual_buffer_pending_jid is None

    def test_the_link_and_send_keys_open_it_too(self):
        for key, name in (("send_message", "_virtual_buffer_compose"),
                          ("open_link", "_virtual_buffer_open_link")):
            panel = _Panel(chat_focus=0)
            w = _Window(panel)
            w._on_virtual_buffer_key("next_chat")
            setattr(w, name, lambda *a: None)
            w._on_virtual_buffer_key(key)
            assert panel.opened == [("Bia", False)], key

    def test_only_starting_a_recording_opens_it_among_the_voice_keys(self):
        panel = _Panel(chat_focus=0)
        w = _Window(panel)
        w._virtual_buffer_voice = lambda action: None
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("send_voice")
        assert panel.opened == []  # a recording of the open chat is not cancelled
        w._on_virtual_buffer_key("start_recording")
        assert panel.opened == [("Bia", False)]

    def test_choosing_the_open_chat_again_opens_nothing(self):
        panel = _Panel(chat_focus=0)
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._on_virtual_buffer_key("previous_chat")
        w._on_virtual_buffer_key("next_item")
        assert panel.opened == []

    def test_opening_another_way_forgets_the_choice(self):
        panel = _Panel(chat_focus=0)
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._virtual_buffer_forget_pending()
        w._on_virtual_buffer_key("next_item")
        assert panel.opened == []

    def test_a_chat_that_left_the_list_is_forgotten(self):
        panel = _Panel(chat_focus=0)
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        panel.chats_list = [panel.chats_list[0]]
        assert w._virtual_buffer_pending_chat() is None
        assert w._virtual_buffer_pending_jid is None


class TestChosenChatSounds:
    def test_the_chosen_chat_counts_as_open_and_the_chat_behind_it_does_not(self):
        from main_window.message_events import MessageEventsMixin

        class Win(_Window):
            _is_open_conversation = MessageEventsMixin._is_open_conversation

        panel = _Panel(chat_focus=0, open_chat="Ana")
        panel.IsShown = lambda: True
        panel.conversation_panel = panel
        panel._matches_open_conversation = lambda jid: jid == "Ana@s.whatsapp.net"
        w = Win(panel)
        assert w._is_open_conversation("Ana@s.whatsapp.net")
        w._on_virtual_buffer_key("next_chat")
        assert w._is_open_conversation("Bia@s.whatsapp.net")
        assert not w._is_open_conversation("Ana@s.whatsapp.net")
        assert not w._virtual_buffer_open_chat_in_view()
        w._virtual_buffer_forget_pending()
        assert w._virtual_buffer_open_chat_in_view()
        assert w._is_open_conversation("Ana@s.whatsapp.net")

    def test_the_choice_stops_counting_once_the_keys_are_with_another_account(self):
        from main_window.message_events import MessageEventsMixin

        class Win(_Window):
            _is_open_conversation = MessageEventsMixin._is_open_conversation

        panel = _Panel(chat_focus=0, open_chat="Ana")
        panel.IsShown = lambda: True
        panel.conversation_panel = panel
        panel._matches_open_conversation = lambda jid: jid == "Ana@s.whatsapp.net"
        w = Win(panel)
        w._on_virtual_buffer_key("next_chat")
        w._virtual_buffer_holds_keys = lambda: False   # handed to another account
        assert w._is_open_conversation("Ana@s.whatsapp.net")
        assert not w._is_open_conversation("Bia@s.whatsapp.net")
        assert not w._virtual_buffer_is_pending("Bia@s.whatsapp.net")
        assert w._virtual_buffer_open_chat_in_view()


class TestComingBack:
    def _chosen(self, **panel_args):
        panel = _Panel(chat_focus=0, **panel_args)
        w = _Window(panel)
        w._on_virtual_buffer_key("next_chat")
        w._virtual_buffer_activation_blocker = lambda: None
        return w, panel

    def test_coming_back_opens_the_chosen_chat_as_the_list_does(self):
        w, panel = self._chosen()
        w._virtual_buffer_open_on_activation()
        assert panel.opened == [("Bia", True)]
        assert w._virtual_buffer_pending_jid is None

    def test_it_opens_again_even_when_it_is_open_already(self):
        w, panel = self._chosen()
        w._on_virtual_buffer_key("previous_chat")  # back on the open chat, Ana
        w._virtual_buffer_open_on_activation()
        assert panel.opened == [("Ana", True)]

    def test_nothing_is_chosen_nothing_opens(self):
        panel = _Panel()
        w = _Window(panel)
        w._virtual_buffer_activation_blocker = lambda: None
        w._virtual_buffer_open_on_activation()
        assert panel.opened == []

    def test_a_dialog_keeps_it_waiting(self):
        w, panel = self._chosen()
        w._virtual_buffer_activation_blocker = lambda: "dialog"
        w._virtual_buffer_open_on_activation()
        assert panel.opened == []
        assert w._virtual_buffer_pending_jid == "Bia@s.whatsapp.net"
        w._virtual_buffer_activation_blocker = lambda: None
        w._virtual_buffer_open_on_activation()
        assert panel.opened == [("Bia", True)]

    @pytest.mark.parametrize("blocker", ["recording", "call"])
    def test_a_recording_or_a_ringing_call_drops_it(self, blocker):
        # A later return, after the user moved on, must not pull them away.
        w, panel = self._chosen()
        w._virtual_buffer_activation_blocker = lambda: blocker
        w._focus_after_restore = lambda: pytest.fail("the recording/call keeps focus")
        w._virtual_buffer_open_on_activation()
        w._virtual_buffer_activation_blocker = lambda: None
        w._virtual_buffer_open_on_activation()
        assert panel.opened == []
        assert w._virtual_buffer_pending_jid is None
        assert w._virtual_buffer_open_chat_in_view()

    def _real_navigation(self, w, panel):
        """navigate_to_conversation forgets the choice, as the panel's does."""
        navigate = panel.navigate_to_conversation

        def forgetting(chat, **kwargs):
            w._virtual_buffer_forget_pending()
            navigate(chat, **kwargs)
        panel.navigate_to_conversation = forgetting

    def test_it_opens_with_focus_even_after_the_messages_buffer_opened_it(self):
        w, panel = self._chosen()
        self._real_navigation(w, panel)
        w._on_virtual_buffer_key("next_item")       # reading it opens it quietly
        assert panel.opened == [("Bia", False)]
        w._virtual_buffer_open_on_activation()
        assert panel.opened == [("Bia", False), ("Bia", True)]
        w._virtual_buffer_open_on_activation()      # once only
        assert len(panel.opened) == 2

    def test_a_chat_opened_another_way_since_wins(self):
        w, panel = self._chosen()
        self._real_navigation(w, panel)
        w._on_virtual_buffer_key("next_item")
        panel.navigate_to_conversation(panel.chats_list[2], take_focus=False)  # a toast
        w._virtual_buffer_open_on_activation()
        assert [name for name, _focus in panel.opened] == ["Bia", "Caio"]

    def test_a_chat_that_left_the_list_opens_nothing(self):
        w, panel = self._chosen()
        panel.chats_list = [panel.chats_list[0]]
        landed = []
        w._focus_after_restore = lambda: landed.append(1)
        w._virtual_buffer_open_on_activation()
        assert panel.opened == []
        assert landed == [1]   # focus still lands, as a plain restore's would

    def test_a_notification_click_wins(self):
        w, panel = self._chosen()
        w._virtual_buffer_forget_pending()  # NotificationManager._do_open
        w._virtual_buffer_open_on_activation()
        assert panel.opened == []


class TestActivationHook:
    """Coming back opens the chosen chat straight from EVT_ACTIVATE (after
    wx's own focus restore), not from the 300 ms presence debounce: there,
    NVDA first read the chat list and then jumped, and a background start or
    a deactivation inside the debounce skipped it."""

    def _activate(self, monkeypatch, active, **attrs):
        from types import SimpleNamespace
        from main_window import window_lifecycle
        from main_window.window_lifecycle import WindowLifecycleMixin

        queued = []
        monkeypatch.setattr(window_lifecycle.wx, "CallAfter",
                            lambda fn, *a, **k: queued.append(fn))
        opened = []
        stub = SimpleNamespace(
            _set_bookmark_zero_hotkey=lambda active: None,
            _pull_shared_shortcuts=lambda: None,
            _retry_pending_language_switch=lambda: None,
            _virtual_buffer_open_on_activation=lambda: opened.append(1),
            **{"background_mode": False, "token": "t", **attrs})
        event = SimpleNamespace(GetActive=lambda: active, Skip=lambda: None)
        WindowLifecycleMixin._on_window_activate(stub, event)
        for fn in queued:
            fn()
        return opened

    @pytest.mark.parametrize("attrs", [{"background_mode": True}, {"token": None}])
    def test_activation_queues_the_open_before_any_early_return(self, monkeypatch, attrs):
        assert self._activate(monkeypatch, True, **attrs) == [1]

    def test_deactivation_does_not_open(self, monkeypatch):
        assert self._activate(monkeypatch, False, background_mode=True) == []

    def test_the_presence_debounce_no_longer_opens_it(self, monkeypatch):
        from types import SimpleNamespace
        from main_window import window_lifecycle
        monkeypatch.setattr(window_lifecycle, "clear_open_conversation_toast",
                            lambda window: None)
        monkeypatch.setattr(window_lifecycle, "refresh_missing_presence",
                            lambda window: None)
        opened = []
        stub = SimpleNamespace(
            _refresh_accounts_menu_if_stale=lambda: None,
            _sync_online_presence=lambda: None,
            _virtual_buffer_open_on_activation=lambda: opened.append(1))
        window_lifecycle.WindowLifecycleMixin._apply_window_activate(stub, True)
        assert opened == []
