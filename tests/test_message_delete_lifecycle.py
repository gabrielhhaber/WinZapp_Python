"""A hundred deletes leave nothing behind: no thread, no held message, no
growth once the first cycles have warmed things up. The dialog is the test's
own answer (a real one is only built on CI), so what is measured is the flow:
the guard flag, the request thread, the lists and the closures it creates."""

import gc
import threading
import tracemalloc
import weakref

import pytest

from tests.delete_flow_stub import CHAT, FlowPanel, message, run_delete
from ui.conversation_panel.delete_dialog import DeleteDecision

ANSWERS = [
    DeleteDecision(True, True, True),      # confirmed, for everyone
    DeleteDecision(True, False, False),    # confirmed, for me, keep the media
    DeleteDecision(False),                 # cancelled / Escape
]


class Tracked(dict):
    """A message that can be watched for being released."""


def _forget_recordings(panel):
    """What the test double writes down is the double's, not the flow's."""
    main = panel.main_window
    for log in (main.local, main.everyone, main.applied, main.spoken,
                panel.removed, panel.cancelled, panel.asked):
        log.clear()


def _cycle(panel, monkeypatch, i, size):
    _forget_recordings(panel)
    msgs = [Tracked(message(f"c{i}-{k}")) for k in range(size)]
    panel._sorted_messages[:] = msgs
    if i % 5 == 0:                         # the bridge refuses
        panel.main_window.accept_everyone = False
    else:
        panel.main_window.accept_everyone = True
    run_delete(panel, monkeypatch, lambda: panel._delete_messages(list(msgs)),
               answer=ANSWERS[i % 3])
    return msgs


@pytest.mark.parametrize("size", [1, 25])
def test_a_hundred_cycles_leave_no_thread_flag_or_reference(monkeypatch, size):
    panel = FlowPanel(CHAT, messages=[])
    threads = threading.active_count()
    first = _cycle(panel, monkeypatch, 0, size)
    probe = weakref.ref(first[0])
    del first
    for i in range(1, 100):
        _cycle(panel, monkeypatch, i, size)
    panel._sorted_messages.clear()
    gc.collect()
    # not ==: a thread an earlier test left behind may end while this one runs
    assert threading.active_count() <= threads
    assert panel._delete_in_progress is False
    assert probe() is None                 # the first batch of messages is not held


def test_memory_stops_growing_after_the_warm_up(monkeypatch):
    panel = FlowPanel(CHAT, messages=[])
    for i in range(30):                    # warm up: caches, interned strings
        _cycle(panel, monkeypatch, i, 10)
    gc.collect()
    tracemalloc.start()
    try:
        before = tracemalloc.take_snapshot()
        for i in range(30, 130):
            _cycle(panel, monkeypatch, i, 10)
        panel._sorted_messages.clear()
        gc.collect()
        grown = sum(s.size_diff for s in tracemalloc.take_snapshot().compare_to(before, "filename")
                    if "client" in str(s.traceback) and ("message_delete" in str(s.traceback)
                                                      or "delete_flow" in str(s.traceback)
                                                      or "delete_dialog" in str(s.traceback)))
    finally:
        tracemalloc.stop()
    assert grown < 64 * 1024, f"the delete flow kept {grown} bytes over 100 cycles"
