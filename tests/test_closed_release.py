"""The messages of a large closed conversation are let go of when it stays
closed (client/ui/conversation_panel/closed_release.py)."""

import gc
import weakref
from types import SimpleNamespace

import pytest

from main_window.message_rules import _MAX_RESIDENT_MESSAGES_PER_CHAT as CAP
from ui.conversation_panel import closed_release as cr

JID, OTHER = "a@s.whatsapp.net", "b@s.whatsapp.net"


class _Msg(dict):
    """A message that a weak reference can watch."""


class _List:
    """Both kinds of list have DeleteAllItems(); Clear() exists too, and the
    WhatsApp-style layout does not hear it."""

    def __init__(self):
        self.cleared = 0

    def DeleteAllItems(self):
        self.cleared += 1

    def Clear(self):
        pytest.fail("the WhatsApp-style layout would not be told")


class _Timer:
    def __init__(self, ms, fn):
        self.ms, self.fn, self.stopped = ms, fn, False

    def Stop(self):
        self.stopped = True


class _Panel:
    """The state the release reads, with *rows* messages paged in: in the rows
    and in the chat's records, the same objects, as history_loading leaves them."""

    def __init__(self, rows=5000):
        messages = [_Msg(key={"id": f"M{i}"}, messageTimestamp=1000 + i) for i in range(rows)]
        self.conversation = None
        self._sorted_messages = list(messages)
        self._all_sorted_messages = list(messages)
        self._messages_offset = 3
        self._messages_signature_cache = ("sig",) * rows
        self.messages_list = _List()
        self._current_audio_id = None
        self._typing_row_list, self._typing_row_text = object(), "typing"
        self.main_window = SimpleNamespace(chats={JID: _chat(messages)})
        self.main_window.get_chat = self.main_window.chats.get
        self.timers = []

    def closed(self, jid=JID):
        cr.schedule_release_of_closed_messages(self, jid, self.later)

    def later(self, ms, fn):
        self.timers.append(_Timer(ms, fn))
        return self.timers[-1]

    def fire(self):
        timer = self.timers[-1]
        assert not timer.stopped
        return timer.fn()

    def records(self, jid=JID):
        return self.main_window.chats[jid]["messages"]["messages"]["records"]


def _chat(messages):
    return {"messages": {"messages": {"records": list(messages), "total": len(messages)}}}


def test_a_newer_page_merged_in_front_is_not_what_goes():
    """_merge_history_into_records() puts a page in front without sorting, and
    the page of the chat's other identifier can be the newer one."""
    panel = _Panel()
    records = panel.records()
    records[:] = records[4000:] + records[:4000]
    panel.closed()
    panel.fire()
    assert [m["key"]["id"] for m in panel.records()] == [f"M{i}" for i in range(5000 - CAP, 5000)]


def test_a_chat_open_again_under_its_phone_number_is_left_alone():
    """Closed as @lid, merged into its phone JID and opened again meanwhile."""
    lid = "1@lid"
    panel = _Panel()
    panel.closed(lid)
    chat = panel.main_window.chats[JID]
    chat["remoteJid"] = JID
    panel.main_window.get_chat = {lid: chat, JID: chat}.get
    panel.conversation = chat
    panel.fire()
    assert len(panel.records()) == 5000


def test_the_rows_and_the_older_records_go_after_the_wait():
    panel = _Panel()
    panel.closed()
    assert panel.timers[0].ms == cr.RELEASE_AFTER_MS and len(panel._sorted_messages) == 5000
    assert panel.fire() is True
    assert panel._sorted_messages == [] and panel._all_sorted_messages == []
    assert panel._messages_offset == 0 and panel._messages_signature_cache is None
    assert panel.messages_list.cleared == 1
    assert [m["key"]["id"] for m in panel.records()] == [f"M{i}" for i in range(5000 - CAP, 5000)]
    assert len(panel.timers) == 1, "nothing is left to ask again for"


def test_the_messages_are_really_freed():
    """Dropping only the rows freed almost nothing: the chat's records held
    every message."""
    panel = _Panel()
    watch = [weakref.ref(m) for m in panel._sorted_messages]
    panel.closed()
    panel.fire()
    gc.collect()
    assert sum(ref() is not None for ref in watch) == CAP


def test_the_typing_row_goes_with_the_rows_that_were_cleared():
    panel = _Panel()
    panel.closed()
    panel.fire()
    assert panel._typing_row_list is None and panel._typing_row_text == ""


def test_a_small_window_is_not_scheduled_at_all():
    panel = _Panel(rows=cr.RELEASE_MIN_ROWS - 1)
    panel.closed()
    assert panel.timers == []


class TestAMessageStillBeingSent:
    def _panel(self):
        from ui.conversation_panel.text_sending import TextSendingMixin

        class Panel(_Panel):
            _mark_message_failed = TextSendingMixin._mark_message_failed
            _mark_message_not_sent = TextSendingMixin._mark_message_not_sent
            _hide_media_transfer_gauge = _render_message_line = lambda self, *a: ""

        panel = Panel()
        message = panel._sorted_messages[-1]
        message.update(_local_pending=True, _local_id="local-1")
        panel._outgoing_virtual_messages = {}
        panel.main_window._schedule_save = lambda dirty_jid=None: None
        panel.messages_list.SetItemText = lambda row, text: None
        return panel, message

    def test_it_keeps_everything_until_the_send_ends(self):
        panel, message = self._panel()
        panel.closed()
        assert panel.fire() is False
        assert len(panel._sorted_messages) == 5000 and len(panel.records()) == 5000
        panel._mark_message_failed("local-1")       # the late result finds its row
        assert message["_send_failed"] and message["_local_pending"] is False
        assert panel.fire() is True
        assert len(panel.records()) == CAP and panel.records()[-1] is message

    def test_records_alone_wait_too(self):
        """Another chat is open meanwhile, so the rows are not this chat's."""
        panel, message = self._panel()
        panel.closed()
        panel.conversation, panel._sorted_messages = {"remoteJid": OTHER}, []
        assert panel.fire() is False and len(panel.records()) == 5000
        message["_local_pending"] = False
        assert panel.fire() is False and len(panel.records()) == CAP
        assert len(panel.timers) == 2


class TestAudio:
    def test_playing_or_paused_keeps_the_rows_its_end_looks_up(self):
        panel = _Panel()
        panel._current_audio_id, panel._is_audio_playing = "M9", False      # paused
        panel.closed()
        assert panel.fire() is False and len(panel._sorted_messages) == 5000
        panel._current_audio_id = None
        assert panel.fire() is True and panel._sorted_messages == []

    def test_a_sequence_cut_short_by_the_close_does_not_keep_them_for_good(self):
        """Its flag stays set when it ends in a closed conversation."""
        panel = _Panel()
        panel._is_in_audio_chain = True
        panel.closed()
        assert panel.fire() is True


class TestOtherConversations:
    def test_the_same_chat_opened_meanwhile_keeps_all(self):
        panel = _Panel()
        panel.closed()
        panel.conversation = {"remoteJid": JID}
        assert panel.fire() is False
        assert len(panel._sorted_messages) == 5000 and len(panel.records()) == 5000
        assert panel.messages_list.cleared == 0 and len(panel.timers) == 1

    def test_another_chat_opened_keeps_its_rows_and_the_closed_one_is_cut(self):
        panel = _Panel()
        panel.closed()
        panel.conversation = {"remoteJid": OTHER}
        assert panel.fire() is False
        assert len(panel._sorted_messages) == 5000 and panel.messages_list.cleared == 0
        assert len(panel.records()) == CAP

    def test_closing_a_small_chat_does_not_forget_the_large_one(self):
        panel = _Panel()
        panel.closed()
        panel._sorted_messages = [_Msg()] * 10          # a small chat was opened...
        panel.closed(OTHER)                             # ...and closed
        assert panel.timers[0].stopped and len(panel.timers) == 2
        assert panel.fire() is False and len(panel.records()) == CAP

    def test_a_chat_that_is_gone_does_not_keep_it_asking(self):
        panel = _Panel()
        panel.closed()
        panel.main_window.chats.clear()
        assert panel.fire() is True and len(panel.timers) == 1

    def test_records_under_the_bound_are_untouched(self):
        panel = _Panel()
        panel.main_window.chats[JID] = _chat([_Msg()] * CAP)
        panel.closed()
        panel.fire()
        assert len(panel.records()) == CAP


def test_a_failure_is_survivable():
    panel = _Panel()
    panel.messages_list.DeleteAllItems = lambda: 1 / 0
    panel.closed()
    assert panel.fire() is False                       # logged, never raised into the event loop


def test_a_destroyed_panel_is_left_alone():
    panel = _Panel()
    panel.closed()
    panel.__class__ = type("Dead", (_Panel,), {"__bool__": lambda self: False})
    assert panel.fire() is False and panel.messages_list.cleared == 0


class _Anything:
    """Answers every call and attribute it was not given."""

    def __init__(self, **given):
        self.__dict__.update(given)

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return _Anything()

    def __call__(self, *_args, **_kwargs):
        return None


class TestTheWiring:
    def test_closing_schedules_the_release_of_that_chat(self, monkeypatch):
        from ui.conversation_panel import conversation_navigation as nav
        panel = _Panel()
        stub = _Anything(
            _mention_panel=_Anything(IsShown=lambda: False), _search_panel=_Anything(IsShown=lambda: False),
            _editing_message_id=None, _quoted_message=None, _last_open_jid=JID,
            conversation={"remoteJid": JID}, _sorted_messages=panel._sorted_messages,
            _closed_release_timer=None, _selection_paint={"owed": {"A"}})
        import wx
        monkeypatch.setattr(wx, "CallLater", panel.later)
        assert nav.ConversationNavigationMixin._close_conversation_core(stub) == (True, JID)
        assert stub._selection_paint is None    # its steps do not go on in the hidden rows
        assert len(panel.timers) == 1 and stub._closed_release_jids == {JID}
        assert stub._closed_release_timer is panel.timers[0]

    def test_destroying_the_panel_stops_the_timer(self):
        from ui.conversation_panel.voice_recording import VoiceRecordingMixin
        timer = _Timer(1, None)
        stub = _Anything(_closed_release_timer=timer, _recording_system_audio=False,
                         _recording_pa=None, _video_player=None)
        event = _Anything(GetEventObject=lambda: stub)
        VoiceRecordingMixin._on_destroy(stub, event)
        assert timer.stopped and stub._closed_release_timer is None
