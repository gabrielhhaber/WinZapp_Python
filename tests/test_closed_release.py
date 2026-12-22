"""A closed conversation's window of messages is let go of when it is large and
the conversation stays closed (client/ui/conversation_panel/closed_release.py)."""

from ui.conversation_panel import closed_release as cr


class _List:
    def __init__(self):
        self.cleared = 0

    def Clear(self):
        self.cleared += 1

    def DeleteAllItems(self):
        self.cleared += 1


class _Timer:
    def __init__(self, ms, fn, *args):
        self.ms, self.fn, self.args, self.stopped = ms, fn, args, False

    def Stop(self):
        self.stopped = True

    def fire(self):
        return self.fn(*self.args)


class _Panel:
    def __init__(self, rows=5000, mode="listbox"):
        self.conversation = None
        self._sorted_messages = [{"i": i} for i in range(rows)]
        self._all_sorted_messages = self._sorted_messages
        self._messages_offset = 3
        self._independent_row_keys = {"k": 1}
        self._row_id_index = {"a": 1}
        self._row_push_index = {"b": 2}
        self._message_list_mode = mode
        self.messages_list = _List()
        self._is_audio_playing = False
        self._is_in_audio_chain = False
        self._prepend_steps_pending = False
        self._typing_row_list = object()
        self._typing_row_text = "typing"


def _scheduled(panel):
    made = []
    cr.schedule_release_of_closed_messages(panel, schedule=lambda ms, fn: made.append(_Timer(ms, fn)) or made[-1])
    return made


def test_a_large_closed_window_is_released_after_the_wait():
    panel = _Panel()
    (timer,) = _scheduled(panel)
    assert timer.ms == cr.RELEASE_AFTER_MS and panel._sorted_messages
    assert timer.fire() is True
    assert panel._sorted_messages == [] and panel._all_sorted_messages == []
    assert panel._messages_offset == 0 and panel._row_id_index is None and panel._row_push_index is None and panel._independent_row_keys == {}
    assert panel.messages_list.cleared == 1


def test_a_small_window_is_not_scheduled_at_all():
    assert _scheduled(_Panel(rows=cr.RELEASE_MIN_ROWS - 1)) == []


def test_a_conversation_opened_meanwhile_keeps_its_rows():
    panel = _Panel()
    (timer,) = _scheduled(panel)
    panel.conversation = {"remoteJid": "x"}
    assert timer.fire() is False and len(panel._sorted_messages) == 5000 and panel.messages_list.cleared == 0


def test_audio_playing_from_the_rows_keeps_them_and_asks_again_later():
    for flag in ("_is_audio_playing", "_is_in_audio_chain", "_prepend_steps_pending"):
        panel = _Panel()
        made = []
        sched = lambda ms, fn: made.append(_Timer(ms, fn)) or made[-1]
        cr.schedule_release_of_closed_messages(panel, schedule=sched)
        setattr(panel, flag, True)
        assert made[0].fire() is False and panel._sorted_messages, flag
        assert len(made) == 2 and made[0].stopped is False      # a new wait was scheduled
        setattr(panel, flag, False)                              # the playback ended
        assert made[1].fire() is True and panel._sorted_messages == [], flag


def test_a_timer_of_an_earlier_close_cannot_release_the_new_conversation():
    panel = _Panel()
    made = []
    sched = lambda ms, fn: made.append(_Timer(ms, fn)) or made[-1]
    cr.schedule_release_of_closed_messages(panel, schedule=sched)        # closed
    panel.conversation = {"remoteJid": "a"}                               # reopened
    cr.schedule_release_of_closed_messages(panel, schedule=sched)         # closed again: the first timer is stopped
    assert made[0].stopped
    panel.conversation = {"remoteJid": "b"}                               # another chat opened
    assert made[1].fire() is False and len(panel._sorted_messages) == 5000
    panel.conversation = None
    cr.schedule_release_of_closed_messages(panel, schedule=sched)         # closed once more
    assert made[2].fire() is True


def test_closing_again_replaces_the_pending_release():
    panel = _Panel()
    (first,) = _scheduled(panel)
    cr.schedule_release_of_closed_messages(panel, schedule=lambda ms, fn: _Timer(ms, fn))
    assert first.stopped


def test_the_classic_list_is_emptied_with_delete_all_items_and_a_failure_is_survivable():
    panel = _Panel(mode="classic")
    (timer,) = _scheduled(panel)
    assert timer.fire() is True and panel.messages_list.cleared == 1
    broken = _Panel()
    broken.messages_list = type("L", (), {"Clear": lambda self: 1 / 0})()
    (timer,) = _scheduled(broken)
    assert timer.fire() is False                       # logged, never raised into the event loop


def test_a_late_result_for_the_released_conversation_finds_the_initial_state():
    """What a late callback sees is what a panel that was never opened holds."""
    panel = _Panel()
    (timer,) = _scheduled(panel)
    timer.fire()
    assert panel._sorted_messages == [] and panel.conversation is None
    assert [m for m in panel._sorted_messages if m.get("i") == 4999] == []


def test_closing_a_conversation_schedules_it():
    import inspect
    from ui.conversation_panel.conversation_navigation import ConversationNavigationMixin
    source = inspect.getsource(ConversationNavigationMixin._close_conversation_core)
    assert "schedule_release_of_closed_messages(self)" in source


def test_the_typing_row_goes_with_the_rows_that_were_cleared():
    panel = _Panel()
    (timer,) = _scheduled(panel)
    timer.fire()
    assert panel._typing_row_list is None and panel._typing_row_text == ""


def test_a_destroyed_panel_is_left_alone():
    panel = _Panel()
    (timer,) = _scheduled(panel)
    panel.__class__ = type("Dead", (_Panel,), {"__bool__": lambda self: False})
    assert timer.fire() is False and panel.messages_list.cleared == 0


def test_destroying_the_panel_stops_the_timer():
    import inspect
    from ui.conversation_panel.voice_recording import VoiceRecordingMixin
    assert "cancel_scheduled_release(self)" in inspect.getsource(VoiceRecordingMixin._on_destroy)
