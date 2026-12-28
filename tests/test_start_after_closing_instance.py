"""A launch that finds the account's previous instance closing waits for it and
starts in its place (core/startup_handoff.py, ipc closing/probe, autostart)."""
import os
import sys
import threading
import time
import uuid

import pytest

import ipc
from core import startup_handoff as handoff


class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = 0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps += 1
        self.now += seconds


def wait(states, acquire_after=None, **kw):
    """states: what each probe answers in turn (the last repeats)."""
    clock = Clock()
    asked = []
    reacquired = []

    def ask(timeout=3.0):
        answer = states[min(len(asked), len(states) - 1)]
        asked.append(answer)
        return answer

    def reacquire():
        reacquired.append(clock.now)
        return acquire_after is not None and clock.now >= acquire_after

    outcome = handoff.wait_out_closing_instance(ask, reacquire, clock=clock, sleep=clock.sleep, **kw)
    return outcome, asked, reacquired, clock


def test_a_running_instance_is_not_waited_for():
    outcome, asked, reacquired, clock = wait([ipc.ALIVE])
    assert outcome == handoff.RUNNING and reacquired == [] and clock.now == 0


def test_an_instance_that_does_not_answer_keeps_the_old_handling():
    outcome, _, reacquired, _ = wait([ipc.NO_ANSWER])
    assert outcome == handoff.NO_ANSWER and len(reacquired) <= 10      # a short, bounded last try


def test_a_closing_instance_is_waited_for_and_replaced_as_soon_as_it_ends():
    outcome, _, reacquired, clock = wait([ipc.CLOSING], acquire_after=3.0)
    assert outcome == handoff.ACQUIRED
    assert 3.0 <= clock.now < 3.5


def test_the_wait_is_bounded_and_does_not_spin():
    outcome, _, reacquired, clock = wait([ipc.CLOSING], budget=45.0)
    assert outcome == handoff.TIMED_OUT
    assert 45.0 <= clock.now < 45.5
    assert len(reacquired) <= 45 / 0.25 + 45 + 2     # four polls a second plus one before each probe, never a busy loop


def test_a_second_launch_that_lost_the_race_finds_the_new_instance_running():
    outcome, asked, _, _ = wait([ipc.CLOSING, ipc.CLOSING, ipc.NO_ANSWER, ipc.ALIVE])
    assert outcome == handoff.RUNNING


def test_a_closing_instance_whose_pipe_is_gone_is_still_waited_for():
    outcome, _, _, _ = wait([ipc.CLOSING, ipc.NO_ANSWER], acquire_after=5.0)
    assert outcome == handoff.ACQUIRED


def test_the_state_is_asked_about_once_a_second_not_every_poll():
    _, asked, reacquired, _ = wait([ipc.CLOSING], budget=10.0)
    assert len(asked) <= 12 and len(reacquired) > 30


# ── the listener's side ──────────────────────────────────────────────────────

def _listener(tmp_path, closing, activated):
    gd = str(tmp_path / "global")
    os.makedirs(gd, exist_ok=True)
    account = uuid.uuid4().hex
    listener = ipc.IpcListener(gd, account, on_activate=activated.append, on_quit=lambda: None,
                               closing_predicate=lambda: closing[0])
    listener.start()
    assert listener.wait_ready(timeout=3.0)
    return gd, account, listener


def test_a_closing_instance_answers_closing_and_shows_nothing(tmp_path):
    activated, closing = [], [True]
    gd, account, listener = _listener(tmp_path, closing, activated)
    try:
        assert ipc.probe_instance(gd, account, timeout=2.0) == ipc.CLOSING
        assert ipc.request_activate(gd, account, timeout=2.0) is False       # not acknowledged
        time.sleep(0.2)
        assert activated == []                                               # never brought forward
    finally:
        listener.stop()


def test_a_running_instance_answers_a_probe_without_activating(tmp_path):
    activated, closing = [], [False]
    gd, account, listener = _listener(tmp_path, closing, activated)
    try:
        assert ipc.probe_instance(gd, account, timeout=2.0) == ipc.ALIVE
        time.sleep(0.2)
        assert activated == []                       # a minimised launch must not wake the window
        assert ipc.request_activate(gd, account, timeout=2.0) is True
        for _ in range(50):
            if activated:
                break
            time.sleep(0.02)
        assert activated == ["user"]
    finally:
        listener.stop()


def test_nobody_listening_is_no_answer(tmp_path):
    gd = str(tmp_path / "global")
    os.makedirs(gd, exist_ok=True)
    assert ipc.probe_instance(gd, uuid.uuid4().hex, timeout=1.0) == ipc.NO_ANSWER


@pytest.mark.skipif(sys.platform != "win32", reason="named mutex")
def test_the_real_mutex_is_taken_when_the_holder_lets_go(monkeypatch):
    import ctypes
    import autostart
    name = "Local\\WinZappTest_%s" % uuid.uuid4().hex
    monkeypatch.setattr(autostart, "_get_dynamic_mutex_name", lambda: name)
    monkeypatch.setattr(autostart, "_mutex_handle", None)
    kernel = ctypes.windll.kernel32
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    holder = kernel.CreateMutexW(None, True, name)            # the "previous instance"
    try:
        assert autostart.acquire_single_instance_mutex() is False
        assert autostart.reacquire_single_instance_mutex() is False   # still held: keep waiting
        releaser = threading.Timer(0.3, lambda: kernel.CloseHandle(holder))
        releaser.start()
        deadline = time.monotonic() + 5
        taken = False
        while time.monotonic() < deadline and not taken:
            taken = autostart.reacquire_single_instance_mutex()
            time.sleep(0.05)
        releaser.join()
        assert taken                                              # exactly one holder at the end
        assert autostart.acquire_single_instance_mutex() is False  # and a later launch sees it held
    finally:
        if autostart._mutex_handle:
            kernel.CloseHandle(autostart._mutex_handle)


@pytest.mark.skipif(sys.platform != "win32", reason="named mutex")
def test_two_waiting_launches_do_not_keep_the_mutex_alive_for_each_other(monkeypatch):
    import ctypes
    import autostart
    name = "Local\\WinZappTest_%s" % uuid.uuid4().hex
    monkeypatch.setattr(autostart, "_get_dynamic_mutex_name", lambda: name)
    kernel = ctypes.windll.kernel32
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    holder = kernel.CreateMutexW(None, True, name)
    other = kernel.CreateMutexW(None, True, name)             # a second waiting launch's handle
    monkeypatch.setattr(autostart, "_mutex_handle", None)
    try:
        assert autostart.reacquire_single_instance_mutex() is False
        assert autostart._mutex_handle is None                # nothing held between polls
        kernel.CloseHandle(holder)
        kernel.CloseHandle(other)
        other = None
        assert autostart.reacquire_single_instance_mutex() is True
    finally:
        if autostart._mutex_handle:
            kernel.CloseHandle(autostart._mutex_handle)
        if other:
            kernel.CloseHandle(other)


# ── the spoken notice ────────────────────────────────────────────────────────

def test_the_notice_is_told_once_and_only_after_a_second_of_waiting():
    told = []
    outcome, _, _, clock = wait([ipc.CLOSING], budget=10.0, on_waiting=lambda: told.append(1), notice_after=1.0)
    assert outcome == handoff.TIMED_OUT and told == [1]


def test_a_quick_handover_needs_no_notice():
    told = []
    outcome, _, _, _ = wait([ipc.CLOSING], acquire_after=0.5, on_waiting=lambda: told.append(1), notice_after=1.0)
    assert outcome == handoff.ACQUIRED and told == []


def test_the_notice_is_spoken_once_off_the_waiting_thread_and_never_for_a_background_launch():
    import threading
    from core.closing_notice import ClosingNotice
    spoken = []
    done = threading.Event()

    def speak(text):
        spoken.append((text, threading.current_thread().name))
        done.set()

    claimed = []
    notice = ClosingNotice("text", background=False, data_dir="x", speak=speak,
                           claim=lambda: (claimed.append(1) or True, None))
    assert notice.announce() is True and notice.announce() is False
    assert done.wait(2) and spoken == [("text", "closing-notice")]
    background = ClosingNotice("text", background=True, data_dir="x", speak=speak, claim=lambda: (True, None))
    assert background.announce() is False and len(spoken) == 1


def test_of_several_waiting_launches_only_one_speaks():
    import ctypes
    from core.closing_notice import _claim_mutex, _mutex_name
    name = _mutex_name("test-dir-" + __import__("uuid").uuid4().hex)
    first, h1 = _claim_mutex(name)
    second, h2 = _claim_mutex(name)
    assert first is True and second is False
    ctypes.windll.kernel32.CloseHandle(h2)
    ctypes.windll.kernel32.CloseHandle(h1)
    third, h3 = _claim_mutex(name)                  # everyone let go: a later closing speaks again
    assert third is True
    ctypes.windll.kernel32.CloseHandle(h3)


def test_a_failing_speech_driver_never_breaks_the_start():
    from core.closing_notice import ClosingNotice
    import threading
    done = threading.Event()

    def speak(_):
        done.set()
        raise RuntimeError("no driver")

    ClosingNotice("t", background=False, data_dir="x", speak=speak, claim=lambda: (True, None)).announce()
    assert done.wait(2)


def test_a_pipe_that_is_gone_a_moment_before_the_mutex_is_still_handed_over():
    outcome, _, _, _ = wait([ipc.NO_ANSWER], acquire_after=1.0)
    assert outcome == handoff.ACQUIRED
    outcome, _, _, _ = wait([ipc.NO_ANSWER])           # nobody ever releases it
    assert outcome == handoff.NO_ANSWER


def test_the_system_voice_fallback_gets_a_com_apartment_and_is_kept_until_it_is_done():
    from core import closing_notice
    events = []

    class Com:
        def CoInitialize(self): events.append("init")
        def CoUninitialize(self): events.append("uninit")

    class Voice:
        object = type("O", (), {"WaitUntilDone": staticmethod(lambda ms: events.append(("wait", ms)))})()
        def speak(self, text, interrupt=False): events.append(("speak", text))
        def is_system_output(self): return True

    class Auto:
        def get_first_available_output(self): return Voice()

    closing_notice._speak_with_screen_reader("hi", auto_factory=Auto, com=Com())
    assert events == ["init", ("speak", "hi"), ("wait", closing_notice.WAIT_FOR_SYSTEM_VOICE_MS), "uninit"]


def test_with_no_output_at_all_com_is_still_released_and_nothing_is_raised():
    from core import closing_notice
    events = []

    class Com:
        def CoInitialize(self): events.append("init")
        def CoUninitialize(self): events.append("uninit")

    class Auto:
        def get_first_available_output(self): return None

    closing_notice._speak_with_screen_reader("hi", auto_factory=Auto, com=Com())
    assert events == ["init", "uninit"]


def test_a_screen_reader_is_not_waited_for():
    from core import closing_notice
    events = []

    class Reader:
        def speak(self, text, interrupt=False): events.append("speak")
        def is_system_output(self): return False

    class Auto:
        def get_first_available_output(self): return Reader()

    closing_notice._speak_with_screen_reader("hi", auto_factory=Auto, com=type("C", (), {"CoInitialize": lambda s: None, "CoUninitialize": lambda s: None})())
    assert events == ["speak"]
