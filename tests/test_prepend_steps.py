"""A big page of older messages goes in as steps with the event loop between.

Every step must leave the panel in a complete state, and a step must not run
on a list that something else rebuilt or on a conversation that was closed.
"""
import pytest

from tests.test_history_window_preservation import (
    JID, _FakeDB, _FakeMainWindow, _Stub, _chat, _msg)
from ui.conversation_panel.prepend_steps import (
    FIRST_STEP_ROWS, PREPEND_STEP_ROWS, next_step_size as _real_next_step_size, run_prepend_steps)


@pytest.fixture(autouse=True)
def _fixed_step_size(monkeypatch):
    """The size of a step stays what the test chose; the tests of the size that
    follows the time put the real function back."""
    import ui.conversation_panel.prepend_steps as steps
    monkeypatch.setattr(steps, "next_step_size", lambda size, elapsed, target=0: size)


@pytest.fixture(autouse=True)
def told(monkeypatch):
    """The rows the screen reader was told about."""
    import ui.conversation_panel.prepend_steps as steps
    rows = []
    monkeypatch.setattr(steps, "announce_row_focus", lambda lst, index: rows.append(index))
    return rows


def _records(panel):
    return panel.conversation["messages"]["messages"]["records"]


def _opened_another(panel):
    """What navigate_to_conversation() resets for another chat."""
    panel.conversation = _chat(records=[_msg("x0")])
    panel._prepend_chain = None
    panel._prepend_steps_pending = False


class _List:
    def __init__(self, focused=0):
        self.focused = focused
        self.log = []

    def GetFocusedItem(self):
        return self.focused

    def Freeze(self):
        self.log.append("freeze")

    def Thaw(self):
        self.log.append("thaw")

    def Focus(self, index):
        self.focused = index
        self.log.append(("focus", index))

    def Select(self, index, on=True):
        self.log.append(("select", index))

    def EnsureVisible(self, index):
        self.log.append(("visible", index))


class _Panel:
    def __init__(self, resident):
        self.conversation = _chat(records=list(resident))
        self.messages_list = _List(0)
        self._sorted_messages = list(resident)
        self._all_sorted_messages = list(resident)
        self._messages_offset = 0
        self._is_loading_more = True
        self.synced = []
        self.windows = []

    def _recompute_unread_sep_idx(self):
        pass

    def _remember_expanded_window(self):
        self.windows.append(len(self._sorted_messages))

    def _sync_message_rows(self, old, new, *, older_page=False, quiet=False):
        assert older_page and quiet
        assert new is self._sorted_messages, "the rows are published before they are written"
        self.synced.append((len(old), len(new)))


def _ids(rows):
    return [m["key"]["id"] for m in rows]


def _run(panel, fresh, size=150):
    queued = []
    run_prepend_steps(panel, fresh, size=size, schedule=queued.append)
    return queued


def _drain(queued):
    while queued:
        queued.pop(0)()


class TestRunPrependSteps:
    def test_the_first_step_runs_now_and_the_rest_wait_for_the_event_loop(self):
        panel = _Panel([_msg(f"r{i}") for i in range(10)])
        fresh = [_msg(f"f{i:03d}") for i in range(400)]
        queued = _run(panel, fresh)
        assert len(panel._sorted_messages) == 160 and len(queued) == 1
        assert panel._is_loading_more and panel._prepend_steps_pending
        # The newest rows went first, so the list is one stretch of the history.
        assert _ids(panel._sorted_messages)[:1] == ["f250"]
        _drain(queued)
        assert _ids(panel._sorted_messages) == _ids(fresh) + [f"r{i}" for i in range(10)]
        assert _ids(panel._all_sorted_messages) == _ids(panel._sorted_messages)
        assert panel.synced == [(10, 160), (160, 310), (310, 410)]
        assert panel.windows == [160, 310, 410]
        assert not panel._is_loading_more and not panel._prepend_steps_pending

    def test_no_step_is_larger_than_the_limit(self):
        panel = _Panel([_msg("r")])
        _drain(_run(panel, [_msg(f"f{i:03d}") for i in range(PREPEND_STEP_ROWS * 3 + 1)]))
        grown = [new - old for old, new in panel.synced]
        assert max(grown) == PREPEND_STEP_ROWS and sum(grown) == PREPEND_STEP_ROWS * 3 + 1

    def test_a_message_that_arrives_between_steps_is_kept(self):
        panel = _Panel([_msg("r0")])
        queued = _run(panel, [_msg(f"f{i:03d}") for i in range(300)])
        live = _msg("live")
        panel._sorted_messages.append(live)          # the live path appends in place
        panel._all_sorted_messages.append(live)
        _drain(queued)
        ids = _ids(panel._sorted_messages)
        assert ids[-2:] == ["r0", "live"] and len(ids) == 302
        assert _ids(panel._all_sorted_messages) == ids

    def test_a_list_rebuilt_in_between_stops_the_steps(self):
        panel = _Panel([_msg("r0")])
        queued = _run(panel, [_msg(f"f{i:03d}") for i in range(450)])
        rebuilt = list(panel._sorted_messages)
        panel._sorted_messages = rebuilt                              # a refresh rebuilt it
        _drain(queued)
        assert panel._sorted_messages is rebuilt and len(rebuilt) == 151
        assert not panel._is_loading_more and not panel._prepend_steps_pending

    def test_a_closed_conversation_stops_the_steps_and_keeps_the_flag_of_the_new_one(self):
        panel = _Panel([_msg("r0")])
        queued = _run(panel, [_msg(f"f{i:03d}") for i in range(450)])
        _opened_another(panel)
        panel._is_loading_more = True          # its own load
        _drain(queued)
        assert len(panel._sorted_messages) == 151 and panel._is_loading_more
        assert not panel._prepend_steps_pending

    def test_a_sync_that_replaces_the_dict_of_the_open_chat_does_not_stop_the_steps(self):
        fresh = [_msg(f"f{i:03d}") for i in range(450)]
        panel = _Panel([_msg("r0")])
        _records(panel)[:0] = fresh
        queued = _run(panel, fresh)
        newer = [dict(m) for m in _records(panel)]
        panel.conversation = _chat(records=newer)       # _refresh_open_conversation_after_sync
        _drain(queued)
        assert _ids(panel._sorted_messages) == _ids(fresh) + ["r0"]
        assert panel._sorted_messages[0] is newer[0], "the record a later edit will change"
        assert not panel._is_loading_more and not panel._prepend_steps_pending

    def test_a_replaced_dict_and_a_rebuilt_list_still_free_the_next_page(self):
        panel = _Panel([_msg("r0")])
        queued = _run(panel, [_msg(f"f{i:03d}") for i in range(450)])
        panel.conversation = _chat(records=list(panel._sorted_messages))
        panel._sorted_messages = list(panel._sorted_messages)
        _drain(queued)
        assert not panel._is_loading_more and not panel._prepend_steps_pending

    @pytest.mark.parametrize("gone", [{"f000", "f200", "f299"}, {f"f{i:03d}" for i in range(300)}])
    def test_a_message_deleted_between_steps_does_not_come_back(self, gone):
        fresh = [_msg(f"f{i:03d}") for i in range(450)]
        panel = _Panel([_msg("r0")])
        _records(panel)[:0] = fresh
        queued = _run(panel, fresh)
        # remove_messages_by_id(): none of them is on screen yet
        panel.conversation["messages"]["messages"]["records"] = [
            m for m in _records(panel) if m["key"]["id"] not in gone]
        _drain(queued)
        assert _ids(panel._sorted_messages) == [
            i for i in _ids(fresh) if i not in gone] + ["r0"]
        assert not panel._is_loading_more

    def test_rows_that_never_were_in_the_records_are_shown(self):
        # _merge_history_into_records() leaves out what is not this chat's
        fresh = [_msg(f"f{i:03d}") for i in range(300)]
        panel = _Panel([_msg("r0")])
        _drain(_run(panel, fresh))
        assert len(panel._sorted_messages) == 301

    def test_the_screen_reader_is_told_once_when_the_page_is_complete(self, told):
        panel = _Panel([_msg("r0"), _msg("r1")])
        queued = _run(panel, [_msg(f"f{i:03d}") for i in range(450)])
        assert told == []
        _drain(queued)
        assert told == [450]

    def test_the_screen_reader_is_not_told_when_the_user_left_the_list(self, told):
        panel = _Panel([_msg("r0"), _msg("r1")])
        queued = _run(panel, [_msg(f"f{i:03d}") for i in range(450)])
        panel.messages_list.HasFocus = lambda: False
        _drain(queued)
        assert told == []

    @pytest.mark.parametrize("moved_to, ends_on", [(151, 451), (149, 449)], ids=["down", "up"])
    def test_a_user_who_moved_between_two_steps_is_followed_from_there(self, told, moved_to, ends_on):
        """The move raised its own event, and the next quiet steps moved that
        row again: without the last event the reader stays on another message."""
        panel = _Panel([_msg("r0"), _msg("r1")])
        lst = panel.messages_list
        sync = panel._sync_message_rows

        def following(old, new, **kw):              # as the Windows list box does
            sync(old, new, **kw)
            lst.focused += len(new) - len(old)
        panel._sync_message_rows = following
        queued = _run(panel, [_msg(f"f{i:03d}") for i in range(450)])
        reading = panel._sorted_messages[moved_to]
        lst.focused = moved_to
        lst.log.clear()
        _drain(queued)
        assert told == [ends_on] and panel._sorted_messages[ends_on] is reading
        assert not any(isinstance(e, tuple) for e in lst.log), "the focus is never forced"

    def test_a_list_destroyed_meanwhile_ends_the_chain_quietly(self):
        panel = _Panel([_msg("r0")])
        queued = _run(panel, [_msg(f"f{i:03d}") for i in range(450)])

        def dead(*_args):
            raise RuntimeError("wrapped C/C++ object has been deleted")
        panel.messages_list.GetFocusedItem = panel.messages_list.Freeze = dead
        _drain(queued)
        assert not panel._is_loading_more and not panel._prepend_steps_pending

    @pytest.mark.parametrize("focused, expected", [(150, [150]), (149, [])],
                             ids=["on the same message", "on another"])
    def test_a_list_rebuilt_in_between(self, told, focused, expected):
        """The rebuild keeps the focus of the message being read without an
        event, and the quiet steps before it had moved that row."""
        panel = _Panel([_msg("r0")])
        queued = _run(panel, [_msg(f"f{i:03d}") for i in range(450)])
        panel._sorted_messages = list(panel._sorted_messages)
        panel.messages_list.focused = focused
        _drain(queued)
        assert told == expected

    def test_a_timer_that_cannot_start_does_not_block_the_next_page(self):
        def no_timer(_fn):
            raise RuntimeError("no timer")
        panel = _Panel([_msg("r0")])
        run_prepend_steps(panel, [_msg(f"f{i:03d}") for i in range(450)], size=150, schedule=no_timer)
        assert not panel._is_loading_more and not panel._prepend_steps_pending

    def test_the_focus_follows_the_row_the_user_was_on(self):
        panel = _Panel([_msg("r0"), _msg("r1")])
        queued = _run(panel, [_msg(f"f{i:03d}") for i in range(300)])
        assert panel.messages_list.focused == 150
        _drain(queued)
        assert panel.messages_list.focused == 300

    def test_a_focus_the_user_moved_is_left_alone(self):
        panel = _Panel([_msg("r0"), _msg("r1")])
        queued = _run(panel, [_msg(f"f{i:03d}") for i in range(450)])
        panel.messages_list.focused = 7                  # the user pressed keys
        panel.messages_list.log.clear()
        _drain(queued)
        assert panel.messages_list.focused == 7
        assert not any(isinstance(e, tuple) and e[0] == "focus" for e in panel.messages_list.log)

    def test_each_step_is_written_inside_a_freeze(self):
        panel = _Panel([_msg("r0")])
        _drain(_run(panel, [_msg(f"f{i:03d}") for i in range(300)]))
        log = [e for e in panel.messages_list.log if e in ("freeze", "thaw")]
        assert log == ["freeze", "thaw", "freeze", "thaw"]


class TestTheLoaderUsesTheSteps:
    @pytest.fixture(autouse=True)
    def _queue(self, monkeypatch):
        self.queued = []
        monkeypatch.setattr("wx.CallAfter", lambda fn, *a, **k: self.queued.append(lambda: fn(*a, **k)))
        monkeypatch.setattr("wx.CallLater", lambda ms, fn, *a, **k: self.queued.append(lambda: fn(*a, **k)))

    def _stub(self, resident_n, page_n):
        resident = [_msg(f"r{i:04d}", 10_000 + i) for i in range(resident_n)]
        page = [_msg(f"o{i:04d}", 5_000 + i) for i in range(page_n)]
        db = _FakeDB([list(reversed(page))])        # the database answers newest first
        mw = _FakeMainWindow(db=db, page_size=page_n)
        stub = _Stub(conversation=_chat(records=list(resident)), main_window=mw,
                     sorted_messages=resident)
        stub._message_list_mode = "listbox"
        return stub, page, resident

    def test_a_big_page_is_not_written_in_one_call_and_ends_complete(self):
        stub, page, resident = self._stub(40, 400)
        writes = []
        real = stub._sync_message_rows
        stub._sync_message_rows = lambda old, new, **kw: (writes.append(len(new) - len(old)), real(old, new, **kw))
        stub._load_older_messages()
        assert stub._is_loading_more, "the next page must wait until this one is on screen"
        assert writes == [FIRST_STEP_ROWS]
        while self.queued:
            self.queued.pop(0)()
        assert sum(writes) == 400 and max(writes) <= 400 and len(writes) > 1
        assert [m["key"]["id"] for m in stub._sorted_messages] == [m["key"]["id"] for m in page + resident]
        assert not stub._is_loading_more

    def test_a_small_page_is_written_at_once(self):
        stub, page, resident = self._stub(40, 100)
        writes = []
        real = stub._sync_message_rows
        stub._sync_message_rows = lambda old, new, **kw: (writes.append(len(new) - len(old)), real(old, new, **kw))
        stub._load_older_messages()
        assert writes == [100] and not self.queued and not stub._is_loading_more


class TestAFailedOrStaleChainNeverBlocksLoading:
    def test_a_step_that_raises_clears_the_flags(self):
        panel = _Panel([_msg("r0")])
        queued = _run(panel, [_msg(f"f{i:03d}") for i in range(450)])

        def broken(old, new, **kw):
            raise RuntimeError("boom")
        panel._sync_message_rows = broken
        _drain(queued)
        assert not panel._is_loading_more and not panel._prepend_steps_pending

    def test_a_stale_chain_does_not_clear_the_flags_of_the_chain_running_now(self):
        panel = _Panel([_msg("r0")])
        old_conversation = panel.conversation
        stale = _run(panel, [_msg(f"a{i:03d}") for i in range(450)])
        _opened_another(panel)                             # another chat opened ...
        panel._sorted_messages = [_msg("x0")]
        panel._all_sorted_messages = list(panel._sorted_messages)
        panel._is_loading_more = True
        current = _run(panel, [_msg(f"b{i:03d}") for i in range(450)])
        _drain(stale)                                       # ... the old chain's step fires late
        assert panel._prepend_steps_pending and panel._is_loading_more and current
        _drain(current)
        assert not panel._prepend_steps_pending and not panel._is_loading_more
        assert old_conversation is not panel.conversation


class TestTheStepFollowsTheTime:
    def test_a_slow_step_shrinks_the_next_one(self):
        next_step_size = _real_next_step_size
        assert next_step_size(150, 0.16) == 75            # four times too slow: halved at most
        assert next_step_size(150, 0.08) == 75
        assert next_step_size(150, 0.05) == 120

    def test_a_fast_step_doubles_the_next_one_at_most(self):
        next_step_size = _real_next_step_size
        assert next_step_size(100, 0.001) == 200
        assert next_step_size(100, 0.0) == 200
        assert next_step_size(100, 0.03) == 133

    def test_the_size_stays_between_the_limits(self):
        from ui.conversation_panel.prepend_steps import MAX_STEP_ROWS, MIN_STEP_ROWS
        next_step_size = _real_next_step_size
        assert next_step_size(400, 0.001) == MAX_STEP_ROWS
        assert next_step_size(12, 10.0) == MIN_STEP_ROWS

    def test_heavy_rows_make_more_and_smaller_steps(self, monkeypatch):
        import ui.conversation_panel.prepend_steps as steps
        now = [0.0]
        monkeypatch.setattr(steps, "_clock", lambda: now[0])
        monkeypatch.setattr(steps, "next_step_size", _real_next_step_size)
        panel = _Panel([_msg("r0")])
        real = panel._sync_message_rows

        def slow(old, new, **kw):
            now[0] += (len(new) - len(old)) * 0.0008     # 0.8 ms a row: 150 rows take 120 ms
            return real(old, new, **kw)
        panel._sync_message_rows = slow
        _drain(_run(panel, [_msg(f"f{i:04d}") for i in range(900)], size=FIRST_STEP_ROWS))
        sizes = [new - old for old, new in panel.synced]
        # 0.8 ms a row: the probe of 40 rows takes 32 ms, so the next steps stay near
        # the 40 ms target (50 rows) and never grow to the 150 a fast machine takes.
        assert sizes[0] == FIRST_STEP_ROWS and max(sizes) <= 80
        assert sum(sizes) == 900 and len(sizes) > 10


def _caret(box):
    import ctypes
    return ctypes.windll.user32.SendMessageW(box.GetHandle(), 0x019F, 0, 0)


class TestEventsRaisedForTheScreenReader:
    """Selection and focus changes are what a screen reader hears. These count
    the calls on a real list box; they do not replace a test with NVDA."""

    @pytest.mark.parametrize("selected, top", [(0, 0), (30, 25)])
    def test_a_quiet_block_keeps_the_same_rows_on_screen(self, wx_app, selected, top):
        from tests.conftest import hidden_frame
        from ui.accessible import CompatListBoxMessagesCtrl
        frame = hidden_frame()
        try:
            box = CompatListBoxMessagesCtrl(frame)
            box.SetSize((300, 200))
            box.InsertItems([f"r{i}" for i in range(100)], 0)
            box.SetSelection(selected)
            box.SetFirstItem(top)
            box.insert_rows(0, [f"n{i}" for i in range(50)], quiet=True)
            assert box.GetTopItem() == top + 50 and box.GetSelection() == selected + 50
        finally:
            frame.Destroy()

    @pytest.mark.parametrize("arrives", ["_on_char_hook", "_on_set_focus"])
    def test_a_key_or_the_focus_finds_the_caret_on_the_selected_row(self, wx_app, arrives):
        from tests.conftest import hidden_frame
        from ui.accessible import CompatListBoxMessagesCtrl
        frame = hidden_frame()
        try:
            box = CompatListBoxMessagesCtrl(frame)
            box.InsertItems(["a", "b", "c"], 0)
            box.SetSelection(1)
            box.insert_rows(0, ["x", "y"], quiet=True)
            assert _caret(box) == 1, "Windows moves it now: settle_row() is not needed"
            box.HasFocus = lambda: True
            event = type("E", (), {"GetKeyCode": lambda s: 317, "ControlDown": lambda s: False,
                                   "Skip": lambda s: None})()
            getattr(box, arrives)(event)
            assert _caret(box) == 3
        finally:
            frame.Destroy()

    @pytest.mark.parametrize("quiet, selections", [(False, 1), (True, 0)])
    def test_a_block_above_the_selected_row(self, wx_app, quiet, selections):
        from tests.conftest import hidden_frame
        from ui.accessible import CompatListBoxMessagesCtrl
        frame = hidden_frame()
        try:
            box = CompatListBoxMessagesCtrl(frame)
            box.InsertItems(["a", "b", "c"], 0)
            box.SetSelection(1)
            calls = []
            real = box.SetSelection
            box.SetSelection = lambda row: (calls.append(row), real(row))
            box.insert_rows(0, ["x", "y"], quiet=quiet)
            assert box.GetSelection() == 3 and len(calls) == selections
            box.insert_rows(5, ["z"], quiet=quiet)
            assert box.GetSelection() == 3
            box.settle_row()
            assert _caret(box) == 3 and len(calls) == (1 if quiet else 2)
        finally:
            frame.Destroy()

    def test_the_row_is_selected_once_for_the_whole_page(self, wx_app, told):
        from tests.conftest import hidden_frame
        from ui.accessible import CompatListBoxMessagesCtrl
        from ui.conversations import ConversationsPanel

        calls = {"select": 0, "focus": 0}

        class Counting(CompatListBoxMessagesCtrl):
            def SetSelection(self, row):
                calls["select"] += 1
                return super().SetSelection(row)

            def SetFocus(self):
                calls["focus"] += 1
                return super().SetFocus()

        class Panel(_Panel):
            _sync_message_rows = ConversationsPanel._sync_message_rows
            _message_row_key = ConversationsPanel._message_row_key

            def _render_message_line(self, msg, index=None, total=None):
                return msg["key"]["id"]

        frame = hidden_frame()
        try:
            resident = [_msg(f"r{i}") for i in range(30)]
            panel = Panel(resident)
            box = Counting(frame)
            box.InsertItems([m["key"]["id"] for m in resident], 0)
            box.SetSelection(0)
            panel.messages_list = box
            panel.messages_list.GetFocusedItem = box.GetSelection
            calls["select"] = calls["focus"] = 0
            real_sync = panel._sync_message_rows
            written = []
            panel._sync_message_rows = lambda old, new, **kw: (written.append(1), real_sync(old, new, **kw))
            queued = _run(panel, [_msg(f"f{i:03d}") for i in range(600)])
            _drain(queued)
            steps = len(written)
            assert steps == 4
            assert calls["select"] == 1, "one for the page: each one reads the row again"
            assert told == [], "a list without the focus says nothing"
            assert _caret(box) == 600, "the arrow keys start from the caret"
            assert calls["focus"] == 0
            assert box.GetSelection() == 600 and box.GetString(600) == "r0"
        finally:
            frame.Destroy()


@pytest.mark.usefixtures("_fixed_step_size")
class TestStepsOnlyWhenMostRowsCanBeKept:
    class _P:
        _message_row_key = staticmethod(lambda m: ("id", m["key"]["id"]))
        main_window = type("W", (), {"settings": {"user_interface": {}}})()
        _message_list_mode = "listbox"

    def _rows(self, n):
        return [_msg(f"r{i}") for i in range(n)]

    def test_nothing_known_yet_means_steps(self):
        from ui.conversation_panel.prepend_steps import steps_pay_off
        assert steps_pay_off(self._P(), self._rows(10))

    def test_mostly_independent_rows_mean_steps(self):
        from ui.conversation_panel.prepend_steps import steps_pay_off
        p = self._P(); rows = self._rows(10)
        p._independent_row_keys = {("id", f"r{i}"): frozenset() for i in range(8)}
        assert steps_pay_off(p, rows)

    def test_rows_that_read_the_list_mean_one_write(self):
        from ui.conversation_panel.prepend_steps import steps_pay_off
        p = self._P(); rows = self._rows(10)
        p._independent_row_keys = {("id", "r0"): frozenset()}      # the concise profile: nearly none
        assert not steps_pay_off(p, rows)


class TestStepsThatCannotPayOff:
    def test_the_classic_list_and_the_position_in_the_text_mean_one_write(self, monkeypatch):
        import ui.conversation_panel.prepend_steps as steps
        from ui.conversation_panel.prepend_steps import steps_pay_off
        classic = type("P", (), {"_message_list_mode": "classic"})()
        assert not steps_pay_off(classic, [_msg("r0")])
        monkeypatch.setattr(steps, "_position_suffix_state", lambda panel: True)
        assert not steps_pay_off(type("P", (), {"_message_list_mode": "listbox"})(), [_msg("r0")])

    def test_steps_that_stay_tiny_finish_the_rest_at_once(self, monkeypatch):
        import ui.conversation_panel.prepend_steps as steps
        now = [0.0]
        monkeypatch.setattr(steps, "_clock", lambda: now[0])
        monkeypatch.setattr(steps, "next_step_size", _real_next_step_size)
        panel = _Panel([_msg("r0")])
        real = panel._sync_message_rows

        def slow(old, new, **kw):
            now[0] += 0.5                      # a step costs half a second whatever its rows
            return real(old, new, **kw)
        panel._sync_message_rows = slow
        _drain(_run(panel, [_msg(f"f{i:04d}") for i in range(900)], size=FIRST_STEP_ROWS))
        sizes = [new - old for old, new in panel.synced]
        assert sum(sizes) == 900 and len(sizes) <= 4, sizes


class TestTheStepsReturnToTheMessageLoop:
    def test_the_default_schedule_is_a_timer_not_a_pending_event(self, monkeypatch):
        """wx.CallAfter events queued while pending events run are run in the
        same batch, so steps chained that way never let a key through."""
        import wx
        later, after = [], []
        monkeypatch.setattr(wx, "CallLater", lambda ms, fn, *a: later.append((ms, fn)))
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a: after.append(fn))
        panel = _Panel([_msg("r0")])
        run_prepend_steps(panel, [_msg(f"f{i:03d}") for i in range(300)], size=100)
        assert len(later) == 1 and later[0][0] >= 1 and not after


class TestMergeOnlyWhenNoWorse:
    def test_a_cost_that_follows_the_rows_is_never_merged(self):
        from ui.conversation_panel.prepend_steps import merge_is_no_worse
        assert not merge_is_no_worse([(20, 0.08), (10, 0.04)], 800)

    def test_a_cost_that_does_not_depend_on_the_rows_is_merged(self):
        from ui.conversation_panel.prepend_steps import merge_is_no_worse
        assert merge_is_no_worse([(20, 0.5), (10, 0.5)], 800)

    def test_one_step_or_big_steps_are_never_enough_to_merge(self):
        from ui.conversation_panel.prepend_steps import merge_is_no_worse
        assert not merge_is_no_worse([(10, 0.5)], 800)
        assert not merge_is_no_worse([(40, 0.5), (20, 0.5)], 800)

    def test_a_smaller_step_that_took_longer_is_noise_and_not_merged(self):
        from ui.conversation_panel.prepend_steps import merge_is_no_worse
        assert not merge_is_no_worse([(20, 0.030), (10, 0.035)], 800)
