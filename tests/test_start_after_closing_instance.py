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
    finally:
        listener.stop()
    assert activated == []                  # never brought forward, not even late: the listener is done


def test_a_running_instance_answers_a_probe_without_activating(tmp_path):
    activated, closing = [], [False]
    gd, account, listener = _listener(tmp_path, closing, activated)
    try:
        assert ipc.probe_instance(gd, account, timeout=2.0) == ipc.ALIVE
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


@pytest.mark.skipif(sys.platform != "win32", reason="named mutex")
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


class _Auto:
    """accessible_output2's Auto over the given outputs."""
    def __init__(self, *outputs):
        self.outputs = list(outputs)

    def get_first_available_output(self):
        return self.outputs[0] if self.outputs else None


class _NoCom:
    def CoInitialize(self): pass
    def CoUninitialize(self): pass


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

    closing_notice._speak_with_screen_reader("hi", {}, auto_factory=lambda: _Auto(Voice()), com=Com())
    assert events == ["init", ("speak", "hi"), ("wait", closing_notice.WAIT_FOR_SYSTEM_VOICE_MS), "uninit"]


def test_with_no_output_at_all_com_is_still_released_and_nothing_is_raised():
    from core import closing_notice
    events = []

    class Com:
        def CoInitialize(self): events.append("init")
        def CoUninitialize(self): events.append("uninit")

    closing_notice._speak_with_screen_reader("hi", {}, auto_factory=_Auto, com=Com())
    assert events == ["init", "uninit"]


def test_a_screen_reader_is_not_waited_for():
    from core import closing_notice
    events = []

    class Reader:
        def speak(self, text, interrupt=False): events.append("speak")
        def is_system_output(self): return False

    closing_notice._speak_with_screen_reader("hi", {}, auto_factory=lambda: _Auto(Reader()), com=_NoCom())
    assert events == ["speak"]


@pytest.mark.parametrize("accessibility", [
    {"sapi_fallback_enabled": False}, {"extended_sr_compat_enabled": False}])
def test_the_notice_obeys_the_accounts_speech_settings(tmp_path, accessibility):
    import json
    from core import closing_notice
    (tmp_path / "settings.json").write_text(json.dumps({"accessibility": accessibility}), encoding="utf-8")
    settings = closing_notice._account_settings(str(tmp_path))
    spoken = []

    class Voice:
        def speak(self, text, **kw): spoken.append(text)
        def is_system_output(self): return True
        def is_active(self): return True

    closing_notice._speak_with_screen_reader("hi", settings, lambda: _Auto(Voice()), _NoCom())
    assert spoken == []
    closing_notice._speak_with_screen_reader("hi", {}, lambda: _Auto(Voice()), _NoCom())
    assert spoken == ["hi"]


def test_settings_that_are_missing_or_broken_mean_the_defaults(tmp_path):
    from core.closing_notice import _account_settings
    assert _account_settings(str(tmp_path)) == {}
    (tmp_path / "settings.json").write_text("{broken", encoding="utf-8")
    assert _account_settings(str(tmp_path)) == {}


def test_a_launch_whose_notice_is_already_claimed_stays_silent():
    from core.closing_notice import ClosingNotice
    notice = ClosingNotice("t", background=False, data_dir="x",
                           speak=lambda text: pytest.fail("spoken twice"), claim=lambda: (False, None))
    assert notice.announce() is False


@pytest.mark.skipif(sys.platform != "win32", reason="named mutex")
def test_letting_go_of_the_notice_lets_a_later_one_speak():
    from core.closing_notice import ClosingNotice
    folder = "test-dir-" + uuid.uuid4().hex
    spoke = threading.Event()

    def notice():
        return ClosingNotice("t", background=False, data_dir=folder, speak=lambda text: spoke.set())

    first, second, later = notice(), notice(), notice()
    assert first.announce() is True and second.announce() is False
    first.release()
    second.release()
    assert later.announce() is True
    later.release()
    assert spoke.wait(2)


# ── the wait, details that only show in odd orders ───────────────────────────

def test_a_launch_that_took_over_and_is_still_opening_is_given_time():
    """The holder said "closing" and ended; another waiting launch took the mutex
    and answers only once its window is built, past this one's first 45 s."""
    clock = Clock()

    def ask(timeout=3.0):
        return ipc.CLOSING if clock.now < 15 else (ipc.NO_ANSWER if clock.now < 50 else ipc.ALIVE)

    outcome = handoff.wait_out_closing_instance(ask, lambda: False, clock=clock, sleep=clock.sleep)
    assert outcome == handoff.RUNNING and 50 <= clock.now < 52


def test_the_extra_time_is_given_only_once():
    outcome, _, _, clock = wait([ipc.CLOSING, ipc.NO_ANSWER], budget=45.0)
    assert outcome == handoff.TIMED_OUT and clock.now < 92


def test_probes_made_while_waiting_are_short():
    clock, timeouts = Clock(), []

    def ask(timeout=None):
        timeouts.append(timeout)
        return ipc.CLOSING

    handoff.wait_out_closing_instance(ask, lambda: False, budget=5.0, clock=clock, sleep=clock.sleep)
    assert timeouts[0] is None and set(timeouts[1:]) == {handoff.PROBE_SECONDS}


def test_the_mutex_is_tried_before_each_probe():
    order, clock = [], Clock()

    def ask(timeout=3.0):
        order.append("ask")
        return ipc.CLOSING

    handoff.wait_out_closing_instance(
        ask, lambda: order.append("mutex"), budget=5.0, poll=1.0, clock=clock, sleep=clock.sleep)
    later = [i for i, step in enumerate(order) if step == "ask"][1:]
    # once at the top of the round, and once more right before the probe
    assert later and all(order[i - 2:i] == ["mutex", "mutex"] for i in later)


# ── what main.py calls ───────────────────────────────────────────────────────

class _Notice:
    released = 0
    def announce(self): pass
    def release(self): self.released += 1


@pytest.mark.parametrize("outcome, first", [
    (handoff.ACQUIRED, True), (handoff.RUNNING, False),
    (handoff.NO_ANSWER, False), (handoff.TIMED_OUT, False)])
def test_only_the_launch_that_holds_the_mutex_starts(outcome, first):
    notice, asked, seen, logged = _Notice(), [], {}, []

    def fake_wait(ask, reacquire, **kw):
        ask(0.5)
        seen.update(kw, reacquire=reacquire)
        return outcome

    got = handoff.take_over_closing_instance(
        "gd", "acc", "data", background=False, notice_text=lambda: "t", wait=fake_wait,
        probe=lambda gd, account, timeout: asked.append((gd, account, timeout)),
        notice=notice, record=lambda reason, account, event: logged.append((reason, account)))
    import autostart
    assert got is first and notice.released == 1
    assert asked == [("gd", "acc", 0.5)]
    assert seen["reacquire"] is autostart.reacquire_single_instance_mutex
    assert seen["on_waiting"] == notice.announce
    # a second launch of a running instance is everyday, the rest is worth a line
    assert logged == ([] if outcome == handoff.RUNNING else [(outcome, "acc")])


def test_a_wait_that_fails_leaves_the_old_handling_and_a_trace():
    notice, logged = _Notice(), []

    def fake_wait(*a, **kw):
        raise OSError("no pipe")

    assert handoff.take_over_closing_instance(
        "gd", "acc", "data", background=True, notice_text=lambda: "t", wait=fake_wait,
        notice=notice, record=lambda reason, account, event: logged.append(reason)) is False
    assert logged == ["failed (OSError)"] and notice.released == 1


def test_without_a_mutex_handle_a_retry_still_answers(monkeypatch):
    """macOS: a file lock takes the mutex's place and leaves no handle."""
    import autostart
    answers = [False, True]
    monkeypatch.setattr(autostart, "_mutex_handle", None)
    monkeypatch.setattr(autostart, "acquire_single_instance_mutex", lambda: answers.pop(0))
    assert autostart.reacquire_single_instance_mutex() is False
    assert autostart.reacquire_single_instance_mutex() is True


# ── the instance that is closing ─────────────────────────────────────────────

@pytest.mark.skipif(sys.platform != "win32", reason="named pipe")
def test_a_peer_that_never_reads_cannot_hold_the_asker(tmp_path):
    """A closing process whose threads are stuck keeps its pipe open."""
    import win32file
    import win32pipe
    gd, account = str(tmp_path), uuid.uuid4().hex
    pipe = win32pipe.CreateNamedPipe(
        ipc._pipe_name(gd, account), win32pipe.PIPE_ACCESS_DUPLEX,
        win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_WAIT, 1, 65536, 65536, 0, None)
    answers, done = [], threading.Event()

    def ask():
        answers.append(ipc.probe_instance(gd, account, timeout=0.3))
        done.set()

    threading.Thread(target=ask, daemon=True).start()
    try:
        assert done.wait(10), "the probe outlived its timeout"
    finally:
        win32file.CloseHandle(pipe)
    assert answers == [ipc.NO_ANSWER]


def test_a_link_for_a_closing_instance_is_answered_closing(tmp_path):
    opened = []
    listener = ipc.IpcListener(
        str(tmp_path), "acc", on_activate=lambda s: None, on_quit=lambda: None,
        on_open_link=opened.append, closing_predicate=lambda: True)
    replies = listener._handle_message(
        '{"cmd": "open_link", "request_id": "1", "link": "https://wa.me/15550100"}')
    assert "closing" in "".join(replies) and opened == []


def test_the_window_tells_its_listener_when_it_is_closing(monkeypatch):
    from types import SimpleNamespace
    from main_window.window_chrome import WindowChromeMixin
    built = {}

    class Listener:
        def __init__(self, *a, **kw): built.update(kw)
        def start(self): pass
        def wait_ready(self, timeout): return True

    monkeypatch.setattr(ipc, "IpcListener", Listener)
    window = SimpleNamespace(global_dir="gd", account_id="acc")
    WindowChromeMixin._start_ipc_listener(window)
    assert built["closing_predicate"]() is False
    window._exit_requested = True
    assert built["closing_predicate"]() is True


def test_the_listener_answers_whether_this_account_is_recording(monkeypatch):
    from types import SimpleNamespace
    from main_window.window_chrome import WindowChromeMixin
    built = {}
    monkeypatch.setattr(ipc, "IpcListener",
                        lambda *a, **k: built.update(k) or SimpleNamespace(
                            start=lambda: None, wait_ready=lambda timeout: True))
    window = SimpleNamespace(global_dir="gd", account_id="acc",
                             status_panel=SimpleNamespace(_is_recording=False))
    WindowChromeMixin._start_ipc_listener(window)
    assert built["recording_predicate"]() is False
    window.status_panel._is_recording = True
    assert built["recording_predicate"]() is True


def _exiting_window(install_takes_over):
    from unittest.mock import Mock
    window = Mock(global_dir=None, account_id=None, _exit_requested=False)
    window._update_checker.install_staged_on_exit.return_value = install_takes_over
    return window


def test_an_exit_says_closing_only_when_nothing_can_take_it_back(monkeypatch):
    """An update installed on exit can fail, and the exit is then asked for again:
    the person may keep the window, which must not go on saying it is closing."""
    from main_window import window_chrome
    from main_window.window_chrome import WindowChromeMixin
    monkeypatch.setattr(window_chrome, "confirm_exit_with_unsent", lambda window: True)
    window = _exiting_window(install_takes_over=True)
    WindowChromeMixin.quit_all_accounts(window)
    assert window._exit_requested is False                 # the installer decides from here

    window = _exiting_window(install_takes_over=False)
    WindowChromeMixin.quit_all_accounts(window)
    assert window._exit_requested is True
    window.real_exit.assert_called_once_with()

    monkeypatch.setattr(window_chrome, "confirm_exit_with_unsent", lambda window: False)
    window = _exiting_window(install_takes_over=False)
    WindowChromeMixin.quit_all_accounts(window)
    assert window._exit_requested is False


def test_a_quit_asked_by_another_account_says_closing_before_the_teardown(monkeypatch):
    from unittest.mock import Mock
    from main_window import window_lifecycle
    monkeypatch.setattr(window_lifecycle, "_arm_hard_exit", lambda *a, **kw: None)
    from main_window.window_chrome import WindowChromeMixin
    window, seen = Mock(_exit_requested=False), []
    window._perform_shutdown.side_effect = lambda: seen.append(window._exit_requested) or True
    WindowChromeMixin._ipc_quit(window)
    assert seen == [True]


def test_the_real_exit_says_closing_before_the_teardown(monkeypatch):
    from unittest.mock import Mock
    from main_window import window_lifecycle
    monkeypatch.setattr(window_lifecycle, "_arm_hard_exit", lambda *a, **kw: None)
    window, seen, done = Mock(_exit_requested=False), [], threading.Event()
    window._perform_shutdown.side_effect = lambda: seen.append(window._exit_requested) or True
    window._terminate_process.side_effect = done.set
    window_lifecycle.WindowLifecycleMixin.real_exit(window)
    assert done.wait(5) and seen == [True]


def test_the_notice_reads_the_settings_of_its_own_account(tmp_path, monkeypatch):
    from core import closing_notice
    (tmp_path / "settings.json").write_text(
        '{"accessibility": {"sapi_fallback_enabled": false}}', encoding="utf-8")
    got, done = [], threading.Event()
    monkeypatch.setattr(closing_notice, "_speak_with_screen_reader",
                        lambda text, settings: (got.append((text, settings)), done.set()))
    closing_notice.ClosingNotice("t", background=False, data_dir=str(tmp_path),
                                 claim=lambda: (True, None)).announce()
    assert done.wait(2)
    assert got == [("t", {"accessibility": {"sapi_fallback_enabled": False}})]


def test_a_process_that_ends_while_it_is_asked_is_no_answer(monkeypatch):
    def gone(*a):
        raise OSError(232, "the pipe is being closed")
    monkeypatch.setattr(ipc, "_send", gone)
    assert ipc.probe_instance("gd", "acc") == ipc.NO_ANSWER


@pytest.mark.parametrize("way_out", ["quit_all_accounts", "_ipc_quit", "real_exit"])
def test_saying_closing_never_comes_before_the_sound_stops(monkeypatch, way_out):
    """One flag tells a launch to wait and marks the sound as stopped: set on its
    own first, it would leave the voice message playing through the exit."""
    from unittest.mock import Mock
    from main import MainWindow
    from main_window import window_chrome, window_lifecycle
    monkeypatch.setattr(window_lifecycle, "_arm_hard_exit", lambda *a, **kw: None)
    monkeypatch.setattr(window_chrome, "confirm_exit_with_unsent", lambda window: True)
    window = _exiting_window(install_takes_over=False)
    window._perform_shutdown.return_value = True
    getattr(MainWindow, way_out)(window)
    window.sound_system.silence_for_exit.assert_called_once_with()
