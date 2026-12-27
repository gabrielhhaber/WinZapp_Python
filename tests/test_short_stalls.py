"""The diagnosis probe for holds between a tenth of a second and two seconds."""

import threading

from core import short_stalls


def _probe(call_after, lines, **kw):
    return short_stalls.ShortStallProbe(
        call_after, lambda: False, log=lambda fmt, *a: lines.append(fmt % a), **kw)


def test_it_is_off_unless_asked_for():
    assert short_stalls.start_if_enabled(None, None, environ={}) is None
    assert not short_stalls.enabled({"WINZAPP_SHORT_STALLS": "0"})
    assert short_stalls.enabled({"WINZAPP_SHORT_STALLS": "1"})


def test_a_prompt_answer_writes_nothing():
    lines = []
    _probe(lambda fn: fn(), lines).ping()
    assert lines == []


def test_a_late_answer_names_where_the_main_thread_was():
    lines, timers = [], []

    def late(fn):
        timers.append(threading.Timer(0.35, fn))
        timers[0].start()

    stop = threading.Event()

    def held_here():
        stop.wait(5)

    holder = threading.Thread(target=held_here)
    holder.start()
    try:
        _probe(late, lines, main_id=holder.ident).ping()
    finally:
        stop.set()
        holder.join(5)
    assert len(lines) == 1 and "held_here" in lines[0] and "test_short_stalls.py" in lines[0]


def test_reports_are_spaced_and_the_skipped_ones_counted():
    now, lines = [0.0], []
    probe = _probe(None, lines, clock=lambda: now[0])
    for moment in (0.0, 0.2, 0.4, 5.0):
        now[0] = moment
        probe._report(0.3, False, ["a.py:1 f"], [])
    assert len(lines) == 2 and "skipped=2" in lines[1]


def test_an_open_menu_is_not_a_stall():
    """wx's PopupMenu is native: only the source line of its caller names it."""
    lines, held = [], threading.Lock()
    held.acquire()

    def on_context_menu(PopupMenu):
        PopupMenu(True, 5)      # a lock's acquire: native too, so it adds no frame

    holder = threading.Thread(target=on_context_menu, args=(held.acquire,))
    holder.start()
    try:
        _probe(lambda fn: threading.Timer(0.35, fn).start(), lines, main_id=holder.ident).ping()
    finally:
        held.release()
        holder.join(5)
    assert lines == []


def test_closing_ends_the_thread():
    probe = short_stalls.ShortStallProbe(lambda fn: fn(), lambda: True)
    probe.run()
