"""The others see this microphone as muted (core/call_mute_state.py)."""
from types import SimpleNamespace

import pytest

from core import call_mute_state, call_teardown
from core.call_mute_state import tell_mute_state
from main import MainWindow


class _Window:
    _uses_neonize = lambda self: True
    toggle_call_microphone = MainWindow.toggle_call_microphone

    def __init__(self, muted=False, **call):
        self._active_voice_call = {"call_id": "C1", **call}
        self._voice_call_last_announced_state = "ACTIVE"
        self._call_audio_session = SimpleNamespace(microphone_muted=muted, desktop_audio=None)
        self._call_audio_session.set_microphone_muted = (
            lambda on: setattr(self._call_audio_session, "microphone_muted", on))
        self.i18n = SimpleNamespace(t=lambda key: key)
        self.sent, self.said, self.status, self.answer = [], [], 200, {}

    def output(self, text, interrupt=False):
        self.said.append(text)

    def _post_call_control(self, endpoint, body, *, timeout):
        assert endpoint == "mute"
        self.sent.append(body)
        if self.status is None:
            raise ConnectionError
        return SimpleNamespace(status_code=self.status, json=lambda: self.answer)


@pytest.fixture(autouse=True)
def threads(monkeypatch):
    """Each worker runs when the test says so."""
    waiting = []
    monkeypatch.setattr(call_mute_state.threading, "Thread", lambda target, args, **kw:
                        SimpleNamespace(start=lambda: waiting.append(lambda: target(*args))))

    def run():
        while waiting:
            waiting.pop(0)()
    return run


def _states(window):
    return [body["muted"] for body in window.sent]


def test_muting_tells_the_call_and_says_only_what_it_always_said(threads):
    window = _Window()
    tell_mute_state(window)         # nothing to tell: a call starts with the microphone on
    threads()
    assert window.sent == []
    window.toggle_call_microphone()
    threads()
    assert window.sent == [{"callId": "C1", "muted": True}]
    window.toggle_call_microphone()
    threads()
    tell_mute_state(window)
    threads()
    assert _states(window) == [True, False]
    assert window.said == ["voice_call_microphone_muted", "voice_call_microphone_unmuted"]


def test_quick_presses_end_with_the_newest_state(threads):
    window = _Window()
    first = window._post_call_control

    def post(*args, **kw):
        if not window.sent:
            window.toggle_call_microphone()         # pressed again while the first is on its way
        return first(*args, **kw)
    window._post_call_control = post
    window.toggle_call_microphone()
    threads()
    assert _states(window) == [True, False]
    window.toggle_call_microphone()
    window.toggle_call_microphone()
    window.toggle_call_microphone()
    threads()
    assert _states(window) == [True, False, True]


def test_muted_before_the_answer_is_told_once_connected(threads):
    window = _Window(muted=True)
    window._voice_call_last_announced_state = ""
    tell_mute_state(window)
    threads()
    assert window.sent == []
    window._voice_call_last_announced_state = "ACTIVE"
    tell_mute_state(window)
    threads()
    assert _states(window) == [True]


def test_the_shared_sound_of_the_computer_is_not_shown_as_silence(threads):
    window = _Window(muted=True)
    tell_mute_state(window)
    threads()
    window._call_audio_session.desktop_audio = object()
    tell_mute_state(window)
    threads()
    assert _states(window) == [True, False]


@pytest.mark.parametrize("status", [500, 409, None])
def test_a_failure_is_silent_and_tried_again_at_the_next_change(threads, status):
    window = _Window(muted=True)
    window.status = status
    tell_mute_state(window)
    threads()
    assert len(window.sent) == 1
    window.status = 200
    tell_mute_state(window)
    threads()
    tell_mute_state(window)
    threads()
    assert _states(window) == [True, True] and window.said == []


@pytest.fixture
def page(monkeypatch):
    """WPPConnect: its engine sends no sound while muted."""
    window = _Window(muted=True)
    window._uses_neonize = lambda: False
    window.pauses = []
    real = call_mute_state._send
    monkeypatch.setattr(call_mute_state, "_send", lambda *args: real(*args, pause=window.pauses.append))
    monkeypatch.setattr(call_mute_state.wx, "CallAfter", lambda fn, *args: fn(*args))
    return window


def _unmute(window, threads, status):
    tell_mute_state(window)
    threads()
    window.status = status
    window.toggle_call_microphone()
    threads()
    return window.said[1:]          # after "microphone unmuted"


def test_with_wppconnect_a_microphone_that_stays_silent_is_tried_again_and_said(threads, page):
    assert _unmute(page, threads, 500) == ["voice_call_unmute_failed"]
    assert _states(page) == [True] + [False] * call_mute_state.UNMUTE_TRIES
    assert len(page.pauses) == call_mute_state.UNMUTE_TRIES - 1
    # muting and unmuting again, as it says, asks once more
    page.status = 200
    page.toggle_call_microphone()
    page.toggle_call_microphone()
    threads()
    assert _states(page)[-1] is False and page.said[-1] == "voice_call_microphone_unmuted"


def test_with_wppconnect_muting_that_fails_is_silent(threads, page):
    # WinZapp itself silences it: nothing is heard, only not shown
    page.status = 500
    tell_mute_state(page)
    threads()
    assert _states(page) == [True] and page.said == []


def test_with_wppconnect_nothing_is_said_of_a_call_that_ended_meanwhile(threads, page):
    first = page._post_call_control

    def post(*args, **kw):
        if len(page.sent) == 1:
            page._active_voice_call = None
        return first(*args, **kw)
    page._post_call_control = post
    assert _unmute(page, threads, 500) == []
    assert _states(page) == [True, False]


def test_with_wppconnect_muted_again_while_it_tries(threads, page):
    pause = page.pauses.append
    page.pauses = SimpleNamespace(append=lambda _s: (
        pause(1), setattr(page._call_audio_session, "microphone_muted", True), tell_mute_state(page)))
    assert _unmute(page, threads, 500) == []


def test_with_wppconnect_a_page_that_did_not_answer_is_asked_again(threads, page):
    page.answer = {"status": "Disconnected", "reason": "probe_timeout"}
    assert _unmute(page, threads, 404) == ["voice_call_unmute_failed"]
    page.status = 200
    tell_mute_state(page)           # any change of the call
    threads()
    assert _states(page)[-1] is False
    page.toggle_call_microphone()
    threads()
    assert _states(page)[-1] is True


def test_with_wppconnect_a_mute_that_failed_may_have_been_applied(threads, page):
    page.status = None              # the client gave up; the page muted a moment later
    assert _unmute(page, threads, 200) == []
    assert _states(page) == [True, False]


def test_with_wppconnect_unmuted_while_a_mute_was_failing(threads, page):
    first = page._post_call_control

    def post(*args, **kw):
        if not page.sent:
            page.toggle_call_microphone()
            page.sent.append(args[1])
            raise TimeoutError
        return first(*args, **kw)
    page._post_call_control = post
    tell_mute_state(page)
    threads()
    assert _states(page) == [True, False]


def test_with_wppconnect_the_same_failure_is_said_once(threads, page):
    assert _unmute(page, threads, 500) == ["voice_call_unmute_failed"]
    for _ in range(3):              # somebody joins, the call window is refreshed
        tell_mute_state(page)
        threads()
    assert page.said.count("voice_call_unmute_failed") == 1
    assert _states(page)[-3:] == [False] * 3        # one try each
    page.toggle_call_microphone()
    page.toggle_call_microphone()
    threads()
    assert page.said.count("voice_call_unmute_failed") == 2


@pytest.mark.parametrize("status, answer", [(501, {}), (404, {}), (404, None)])
def test_an_engine_without_it_is_asked_once(threads, status, answer):
    window = _Window(muted=True)
    window.status, window.answer = status, answer
    for _ in range(3):
        tell_mute_state(window)
        threads()
    assert len(window.sent) == 1


@pytest.mark.parametrize("change", [
    lambda window: setattr(window, "_active_voice_call", None),
    lambda window: setattr(window, "_call_audio_session", None),        # a device switch
    lambda window: window._active_voice_call.update(call_id="outgoing:x"),
])
def test_nothing_to_tell(threads, change):
    window = _Window(muted=True)
    change(window)
    tell_mute_state(window)
    threads()
    assert window.sent == []


def test_what_changed_while_offline_is_told_when_the_connection_is_back(threads, monkeypatch):
    window = _Window(muted=True)
    window._wa_connected = True
    monkeypatch.setattr(call_teardown, "_bridge_call_live", lambda *args: True)
    monkeypatch.setattr(call_teardown.wx, "CallAfter", lambda fn, *args: fn(*args))
    call_teardown._hold_call(window, window._active_voice_call, pause=lambda _s: None)
    threads()
    assert _states(window) == [True]
