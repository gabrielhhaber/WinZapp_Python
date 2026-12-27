"""PortAudio is started and stopped here only, one thread at a time.

Pa_Initialize and Pa_Terminate are not thread-safe: two threads in them, or one
stopping PortAudio while another reads the device list, end the process
(access violation or heap corruption, without a Python error). Settings lists
the microphones in a thread while a recording, a dictation or an OK in the same
window may start PortAudio in another.

The main thread waits a limited time for its turn, so a driver that hangs in a
thread does not hang the window; any other thread waits as long as it takes.
"""

import contextlib
import threading

#: How long the main thread waits for its turn.
MAIN_THREAD_WAIT_SECONDS = 3.0

# Reentrant: a function that holds PortAudio may call another that does.
_turn = threading.RLock()


class PortAudioBusy(RuntimeError):
    """Another thread is still in PortAudio."""


@contextlib.contextmanager
def own_turn():
    """For whoever has to end PortAudio and start it again as one step
    (macos/winzapp_mac/audio_mac.py); start(), stop() and session() take it."""
    main = threading.current_thread() is threading.main_thread()
    if not _turn.acquire(timeout=MAIN_THREAD_WAIT_SECONDS if main else -1):
        raise PortAudioBusy("another thread is using PortAudio")
    try:
        yield
    finally:
        _turn.release()


def start(module):
    """A `module.PyAudio()` to keep, for a recording. End it with stop()."""
    with own_turn():
        return module.PyAudio()


def stop(pa):
    """End what start() returned. Never raises."""
    try:
        with own_turn():
            pa.terminate()
    except Exception:
        pass


@contextlib.contextmanager
def session(module):
    """A `module.PyAudio()` for a question asked at once (a list, a test): no
    other thread starts or stops PortAudio meanwhile."""
    with own_turn():
        pa = module.PyAudio()
        try:
            yield pa
        finally:
            stop(pa)
