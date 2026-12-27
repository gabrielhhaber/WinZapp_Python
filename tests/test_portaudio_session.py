"""PortAudio is started and stopped by one thread at a time
(core/portaudio_session.py). Two at once end the process: the microphones are
listed in a thread while Settings is open, and OK, a recording or a dictation
may start PortAudio meanwhile."""

import ast
import pathlib
import threading
import types

import pytest

from core import audio_devices, portaudio_session

CLIENT = pathlib.Path(__file__).resolve().parents[1] / "client"
MACOS = CLIENT.parent / "macos" / "winzapp_mac"


class _Module:
    """pyaudio, noting whether two threads were ever inside it at once."""

    paWASAPI = 13

    def __init__(self):
        self.inside = 0
        self.overlapped = False
        self.started = 0
        self.ended = 0
        self.in_listing = threading.Event()
        self.go_on = threading.Event()
        self.hold = False

    def PyAudio(self):
        module = self
        module._enter()
        module.started += 1

        class _Pa:
            def get_host_api_info_by_type(self, _type):
                if module.hold:
                    module.in_listing.set()
                    module.go_on.wait(10)
                return {"index": 0, "deviceCount": 1}

            def get_device_info_by_host_api_device_index(self, _api, _index):
                return {"index": 7, "name": "Mic", "maxInputChannels": 1}

            def terminate(self):
                module.ended += 1
                module.inside -= 1

        return _Pa()

    def _enter(self):
        self.overlapped = self.overlapped or self.inside > 0
        self.inside += 1


@pytest.fixture
def module(monkeypatch):
    fake = _Module()
    monkeypatch.setattr(audio_devices, "pyaudio", fake)
    return fake


def _in_thread(function):
    thread = threading.Thread(target=function, daemon=True)
    thread.start()
    return thread


def test_a_second_listing_waits_for_the_first(module):
    module.hold = True
    found = []
    first = _in_thread(lambda: found.append(audio_devices.enumerate_input_devices()))
    assert module.in_listing.wait(10)
    second = _in_thread(lambda: found.append(audio_devices.enumerate_input_devices()))
    assert module.started == 1
    module.go_on.set()
    first.join(10)
    second.join(10)
    assert found == [[(7, "Mic")], [(7, "Mic")]]
    assert module.started == module.ended == 2 and not module.overlapped


def test_a_recording_waits_for_a_listing_to_end(module):
    module.hold = True
    listing = _in_thread(audio_devices.enumerate_input_devices)
    assert module.in_listing.wait(10)
    started = []
    recording = _in_thread(lambda: started.append(portaudio_session.start(module)))
    assert started == []
    module.go_on.set()
    listing.join(10)
    recording.join(10)
    assert len(started) == 1 and not module.overlapped


def test_the_main_thread_does_not_wait_for_ever(module, monkeypatch):
    """A driver that hangs in the listing must not hang the window."""
    monkeypatch.setattr(portaudio_session, "MAIN_THREAD_WAIT_SECONDS", 0.01)
    module.hold = True
    listing = _in_thread(audio_devices.enumerate_input_devices)
    assert module.in_listing.wait(10)
    with pytest.raises(portaudio_session.PortAudioBusy):
        portaudio_session.start(module)
    assert audio_devices.enumerate_input_devices() == []
    assert audio_devices.test_input_device(7) is False, "said as not usable, never raised"
    module.go_on.set()
    listing.join(10)
    assert module.started == 1


def test_it_is_ended_and_let_go_when_the_question_fails(module):
    with pytest.raises(OSError):
        with portaudio_session.session(module):
            raise OSError("driver")
    assert module.ended == 1
    done = _in_thread(lambda: portaudio_session.start(module))
    done.join(10)
    assert module.started == 2


def test_a_start_that_fails_lets_go():
    def fail():
        raise OSError("no audio service")
    with pytest.raises(OSError):
        portaudio_session.start(types.SimpleNamespace(PyAudio=fail))
    done = _in_thread(lambda: portaudio_session.start(types.SimpleNamespace(PyAudio=object)))
    done.join(10)
    assert not done.is_alive()


def test_stopping_never_raises():
    portaudio_session.stop(types.SimpleNamespace(terminate=lambda: 1 / 0))


def _sources():
    folders = [CLIENT / name for name in ("core", "ui", "main_window", "status_tab")]
    folders.append(MACOS)
    return [*CLIENT.glob("*.py"), *(p for folder in folders for p in folder.rglob("*.py"))]


def test_nobody_else_starts_or_ends_portaudio():
    """A `PyAudio()` of its own is outside the turn, and the crash is back. So
    is the class kept to be called later; and a module that uses PyAudio may
    not `terminate()` it on its own. audio_mac.py is the class itself."""
    offenders = []
    for path in _sources():
        if path.name in ("portaudio_session.py", "audio_mac.py"):
            continue
        text = path.read_text(encoding="utf-8-sig")
        if "pyaudio" not in text.lower():
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Attribute) and node.attr in ("PyAudio", "terminate"):
                offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == []


def test_the_mac_rebuild_is_one_step(monkeypatch):
    """audio_mac.HealingPyAudio ends PortAudio and starts it again: another
    thread between the two would be the overlap."""
    pytest.importorskip("pyaudio")
    monkeypatch.syspath_prepend(str(MACOS.parent))
    from winzapp_mac import audio_mac
    held = []

    def note(self):
        other = _in_thread(lambda: held.append(not portaudio_session._turn.acquire(blocking=False)))
        other.join(10)

    monkeypatch.setattr(audio_mac._OrigPyAudio, "terminate", note)
    monkeypatch.setattr(audio_mac._OrigPyAudio, "__init__", note)
    monkeypatch.setattr(audio_mac._OrigPyAudio, "get_device_count", lambda self: 0)
    pa = audio_mac.HealingPyAudio.__new__(audio_mac.HealingPyAudio)
    pa._reinitialise()
    assert held == [True, True]
