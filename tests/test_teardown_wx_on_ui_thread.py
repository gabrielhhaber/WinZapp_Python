"""The shutdown's wx steps run on the UI thread, never holding the exit.

_perform_shutdown() runs on the winzapp-shutdown thread. It stopped two
wx.Timers, closed the incoming-call popups and removed the tray icon from
there; wx objects belong to the thread that runs the main loop. The steps
are now handed to that thread and waited for with a deadline.
"""

import inspect
import threading

from main_window import window_lifecycle
from main_window.window_lifecycle import run_teardown_step_on_ui_thread


def test_on_the_ui_thread_the_step_runs_at_once(monkeypatch):
    monkeypatch.setattr(window_lifecycle.wx, "IsMainThread", lambda: True)
    monkeypatch.setattr(window_lifecycle.wx, "CallAfter",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("queued")))
    ran = []
    run_teardown_step_on_ui_thread(lambda: ran.append(1))
    assert ran == [1]


def test_from_a_worker_it_is_handed_to_the_ui_thread_and_waited_for(monkeypatch):
    monkeypatch.setattr(window_lifecycle.wx, "IsMainThread", lambda: False)
    ui = []

    def _call_after(fn):
        # A stand-in UI thread runs it.
        t = threading.Thread(target=fn, name="fake-ui")
        ui.append(t)
        t.start()

    monkeypatch.setattr(window_lifecycle.wx, "CallAfter", _call_after)
    ran_on = []
    run_teardown_step_on_ui_thread(lambda: ran_on.append(threading.current_thread().name))
    assert ran_on == ["fake-ui"]       # waited: it already ran when this returned


def test_a_ui_thread_that_never_answers_does_not_hold_the_exit(monkeypatch, caplog):
    monkeypatch.setattr(window_lifecycle.wx, "IsMainThread", lambda: False)
    monkeypatch.setattr(window_lifecycle.wx, "CallAfter", lambda fn: None)   # never runs
    run_teardown_step_on_ui_thread(lambda: None, timeout=0.05)
    assert any("did not run a teardown step" in r.getMessage() for r in caplog.records)


def test_with_no_main_loop_left_it_runs_here(monkeypatch):
    monkeypatch.setattr(window_lifecycle.wx, "IsMainThread", lambda: False)

    def _gone(fn):
        raise RuntimeError("no wx.App")

    monkeypatch.setattr(window_lifecycle.wx, "CallAfter", _gone)
    ran = []
    run_teardown_step_on_ui_thread(lambda: ran.append(1))
    assert ran == [1]


def test_the_shutdown_uses_it_for_every_wx_step():
    src = inspect.getsource(window_lifecycle.WindowLifecycleMixin._perform_shutdown)
    # Each wx step goes through the UI-thread helper, via exit_step() so one that
    # fails cannot stop the rest: three steps, named as the helper's argument.
    assert src.count("exit_step(\"presence timers\", run_teardown_step_on_ui_thread") == 1
    assert src.count("exit_step(\"call dialogs\", run_teardown_step_on_ui_thread") == 1
    assert src.count("exit_step(\"tray icon\", run_teardown_step_on_ui_thread") == 1
    for wx_call in ("_presence_timer.Stop()", "RemoveIcon()", "_close_incoming_call_dialog("):
        line = next(l for l in src.splitlines() if wx_call in l)
        # Inside a nested def (8 more spaces than the method body), not inline.
        assert line.startswith(" " * 16), line
