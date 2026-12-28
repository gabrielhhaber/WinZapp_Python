"""Why a voice message stopped decides whether the next one starts.

Only BASS's own end signal makes a stop near the end "the end". An explicit
stop, an exit, a lost device or an output stopped from outside leave the
channel just as close to its length (measured, 10 to 200 ms before the end),
and none of them may mark the message as played or start the next one.
"""
from types import SimpleNamespace

import pytest

from core.playback_state import END_SIGNAL_GRACE_SECONDS, finish_verdict
from ui.conversation_panel.audio_playback import AudioPlaybackMixin


class Signal:
    def __init__(self, fired=False, installed=True):
        self.installed = installed
        self._fired = fired

    def is_set(self):
        return self._fired


class Flow:
    """The real timer tick and the real _stop_audio on a stub panel; counts
    what the end of a message started."""

    def __init__(self, monkeypatch, *, stopped, pos, length, signal):
        import ui.conversation_panel.audio_playback as module
        monkeypatch.setattr(module, "end_marks_played", lambda m: True)
        self.module = module
        self.calls = {"chain": 0, "played": 0, "hide": 0}
        self.clock = [100.0]
        monkeypatch.setattr(module.time, "monotonic", lambda: self.clock[0])
        channel = SimpleNamespace(is_stopped=stopped, get_position=lambda: pos,
                                  get_length=lambda: length, stop=lambda: None)
        panel = SimpleNamespace(
            _audio_tempo_ctrl=None, _audio_stream=channel, _is_audio_playing=True,
            _current_audio_id="A", _current_video_msg_id=None, _audio_end_signal=signal,
            _sorted_messages=[{"key": {"id": "A"}}], _in_auto_timer_stop=False,
            _audio_timer=SimpleNamespace(Stop=lambda: None, IsRunning=lambda: False),
            _audio_temp_file=None, _audio_controls_anchor_id=None,
            main_window=SimpleNamespace(
                mark_audio_message_played=lambda *a, **k: self.calls.__setitem__("played", self.calls["played"] + 1),
                request_status_bar_repaint=lambda: None),
        )
        panel._cancel_pending_chain_timers = lambda: None
        panel._release_chain_held_repaints = lambda: None
        panel._hold_status_repaints_until_chain_ends = lambda: None
        panel._hide_audio_controls = lambda: self.calls.__setitem__("hide", self.calls["hide"] + 1)
        panel._next_message_is_chainable_audio = lambda i: True
        panel._auto_chain_next_audio = lambda *a, **k: self.calls.__setitem__("chain", self.calls["chain"] + 1)
        panel._stop_audio = lambda: AudioPlaybackMixin._stop_audio(panel)
        self.panel = panel

    def tick(self):
        AudioPlaybackMixin.on_audio_timer(self.panel, None)


LENGTH = 132300


def test_a_natural_end_marks_played_and_starts_the_next_message_once(monkeypatch):
    flow = Flow(monkeypatch, stopped=True, pos=LENGTH, length=LENGTH, signal=Signal(fired=True))
    flow.tick()
    flow.tick()                         # a second tick finds nothing loaded
    assert flow.calls == {"chain": 1, "played": 1, "hide": 1}


def test_an_explicit_stop_a_moment_before_the_end_starts_nothing(monkeypatch):
    flow = Flow(monkeypatch, stopped=True, pos=LENGTH - 44, length=LENGTH, signal=Signal(fired=False))
    AudioPlaybackMixin._stop_audio(flow.panel)      # the user's stop unloads it first
    flow.tick()
    assert flow.panel._audio_stream is None
    assert flow.calls == {"chain": 0, "played": 0, "hide": 0}


@pytest.mark.parametrize("milliseconds", [1, 10, 50, 100, 200])
def test_a_stop_from_outside_near_the_end_is_a_cut_off(monkeypatch, milliseconds):
    """Exit, a lost device or a stopped output: stopped near the end, no end signal."""
    flow = Flow(monkeypatch, stopped=True, pos=LENGTH - 44 * milliseconds, length=LENGTH,
                signal=Signal(fired=False))
    flow.tick()                                      # waits for the signal
    assert flow.calls["chain"] == 0
    flow.clock[0] += END_SIGNAL_GRACE_SECONDS + 0.01
    flow.tick()
    assert flow.calls == {"chain": 0, "played": 0, "hide": 1}
    assert flow.panel._audio_stream is None          # unloaded, not left playing


def test_the_end_signal_arriving_after_the_stop_still_counts(monkeypatch):
    signal = Signal(fired=False)
    flow = Flow(monkeypatch, stopped=True, pos=LENGTH, length=LENGTH, signal=signal)
    flow.tick()
    assert flow.calls["chain"] == 0                  # not yet decided
    signal._fired = True
    flow.clock[0] += 0.03
    flow.tick()
    assert flow.calls == {"chain": 1, "played": 1, "hide": 1}


def test_without_an_installed_signal_the_position_decides_as_before():
    assert finish_verdict(LENGTH, LENGTH, None, 0) == "completed"
    assert finish_verdict(LENGTH, LENGTH, Signal(installed=False), 0) == "completed"
    assert finish_verdict(10, LENGTH, Signal(installed=False), 0) == "cut_off"


def test_a_stop_far_from_the_end_is_a_cut_off_at_once():
    assert finish_verdict(1000, LENGTH, Signal(fired=False), 0) == "cut_off"


def test_a_device_lost_channel_with_a_freed_handle_starts_nothing(monkeypatch):
    flow = Flow(monkeypatch, stopped=True, pos=LENGTH, length=LENGTH, signal=Signal(fired=False))

    def dead():
        raise RuntimeError("5: invalid handle")

    flow.panel._audio_stream.get_position = dead
    flow.tick()
    assert flow.calls == {"chain": 0, "played": 0, "hide": 0}
    assert flow.panel._is_audio_playing is False


def _real_bass():
    try:
        import core.sound_system  # noqa: F401  (puts the BASS libraries on the path)
        from sound_lib.external import pybass as bass
    except Exception:
        pytest.skip("BASS is not available")
    if not bass.BASS_Init(0, 44100, 0, 0, None):       # device 0: no sound, no hardware
        pytest.skip("BASS could not start on the no-sound device")
    return bass


@pytest.mark.parametrize("tempo", [0, 50, 100])
def test_real_bass_end_signal_separates_the_end_from_a_stop(tempo, tmp_path):
    """Real BASS on the no-sound device: the signal fires at a natural end and
    never when the whole output is stopped just before it."""
    import math
    import struct
    import time
    import wave
    bass = _real_bass()
    try:
        import sound_lib.stream as stream
        from sound_lib.effects.tempo import Tempo
        from core.end_signal import EndSignal
        path = str(tmp_path / "clip.wav")
        rate = 22050
        with wave.open(path, "wb") as clip:
            clip.setnchannels(1)
            clip.setsampwidth(2)
            clip.setframerate(rate)
            clip.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 9))) for i in range(rate)))

        def play(stop_early):
            fx = Tempo(stream.FileStream(file=path, decode=True))
            fx.tempo = tempo
            signal = EndSignal(fx.handle)
            fx.play()
            deadline = time.time() + 6
            if stop_early:
                end = fx.get_length() - rate * 2 // 10            # 100 ms before the end
                while time.time() < deadline and fx.get_position() < end and not fx.is_stopped:
                    time.sleep(0.002)
                bass.BASS_Stop()
            else:
                while time.time() < deadline and not fx.is_stopped:
                    time.sleep(0.005)
            time.sleep(0.2)
            return signal.installed, signal.is_set()

        assert play(False) == (True, True)
        bass.BASS_Start()
        assert play(True) == (True, False)
    finally:
        bass.BASS_Free()


def test_a_cut_off_in_a_chain_releases_the_chain_and_the_held_repaints(monkeypatch):
    flow = Flow(monkeypatch, stopped=True, pos=LENGTH - 44, length=LENGTH, signal=Signal(fired=False))
    released = []
    flow.panel._is_in_audio_chain = True
    flow.panel._release_chain_held_repaints = lambda: released.append(1)
    flow.tick()
    flow.clock[0] += END_SIGNAL_GRACE_SECONDS + 0.01
    flow.tick()
    assert flow.panel._is_in_audio_chain is False and released == [1]
    assert flow.calls["chain"] == 0


def test_reopening_the_stream_forgets_an_old_wait(monkeypatch):
    import ui.conversation_panel.audio_playback as module
    monkeypatch.setattr(module, "EndSignal", lambda handle: Signal())
    monkeypatch.setattr(module, "sl_stream", SimpleNamespace(FileStream=lambda **k: SimpleNamespace(handle=1)))
    monkeypatch.setattr(module, "Tempo", lambda s: SimpleNamespace(handle=2, tempo=0))
    panel = SimpleNamespace(_audio_temp_file="x", _audio_speed_steps=[1.0], _audio_speed_index=0,
                            _audio_tempo_map={1.0: 0}, _audio_end_wait_since=123.0)
    AudioPlaybackMixin._open_audio_stream_from_temp_file(panel)
    assert panel._audio_end_wait_since is None


# ── the callback's life (core/end_signal.py) ─────────────────────────────────

def test_an_unused_end_signal_is_released_without_a_garbage_collector_run():
    import gc
    import weakref
    from core.end_signal import EndSignal
    gc.disable()
    try:
        signal = EndSignal(0)                      # no channel: nothing registered, still no cycle
        ref = weakref.ref(signal)
        del signal
        assert ref() is None                       # reference counting alone frees it
    finally:
        gc.enable()


def test_closing_removes_the_registration_retires_the_callback_and_is_idempotent():
    bass = _real_bass()
    import wave
    import struct
    import tempfile
    import os
    from core import end_signal
    from core.end_signal import EndSignal
    path = os.path.join(tempfile.mkdtemp(), "c.wav")
    try:
        with wave.open(path, "wb") as clip:
            clip.setnchannels(1)
            clip.setsampwidth(2)
            clip.setframerate(44100)
            clip.writeframes(struct.pack("<h", 0) * 4410)
        before = end_signal.live_count()
        handle = bass.BASS_StreamCreateFile(False, path.encode(), 0, 0, 0)
        signal = EndSignal(handle)
        assert signal.installed and end_signal.live_count() == before + 1
        signal.close()
        signal.close()
        assert not signal.installed and end_signal.live_count() == before
        bass.BASS_StreamFree(handle)
        signal.close()                             # after the channel is gone: still harmless
    finally:
        bass.BASS_Free()
        try:
            os.unlink(path)
            os.rmdir(os.path.dirname(path))
        except OSError:
            pass


def test_a_close_on_a_freed_channel_and_a_none_never_raise():
    from core.end_signal import EndSignal, close_signal
    close_signal(None)
    signal = EndSignal(0)
    close_signal(signal)
    close_signal(signal)


def test_many_cycles_leave_no_registration():
    bass = _real_bass()
    import wave
    import struct
    import tempfile
    import os
    from core import end_signal
    from core.end_signal import EndSignal, close_signal
    path = os.path.join(tempfile.mkdtemp(), "c.wav")
    try:
        with wave.open(path, "wb") as clip:
            clip.setnchannels(1)
            clip.setsampwidth(2)
            clip.setframerate(44100)
            clip.writeframes(struct.pack("<h", 0) * 2205)        # 50 ms
        before = end_signal.live_count()
        live_before = len(end_signal._LIVE)
        for number in range(150):
            handle = bass.BASS_StreamCreateFile(False, path.encode(), 0, 0, 0)
            signal = EndSignal(handle)
            bass.BASS_ChannelPlay(handle, False)
            if number % 3 == 0:
                bass.BASS_ChannelStop(handle)                    # cut off
            bass.BASS_StreamFree(handle)
            close_signal(signal)
        assert end_signal.live_count() == before
        assert len(end_signal._LIVE) == live_before
    finally:
        bass.BASS_Free()
        try:
            os.unlink(path)
            os.rmdir(os.path.dirname(path))
        except OSError:
            pass


def test_the_panel_closes_the_signal_of_the_channel_it_replaces_and_of_a_stop():
    import ui.conversation_panel.audio_playback as playback
    closed = []

    class Signal:
        def close(self):
            closed.append(1)

    panel = SimpleNamespace(_audio_end_signal=Signal())
    playback.close_signal(panel._audio_end_signal)
    assert closed == [1]
    assert "close_signal(getattr(self, \"_audio_end_signal\", None))" in __import__("inspect").getsource(
        playback.AudioPlaybackMixin._stop_audio)


def test_there_is_one_permanent_native_callback_and_registrations_are_only_numbers():
    from core import end_signal
    bass = _real_bass()
    try:
        first = end_signal._callback(bass)
        second = end_signal._callback(bass)
        assert first is second                      # never recreated, so never freed under BASS
    finally:
        bass.BASS_Free()


def test_a_late_call_for_a_closed_or_unknown_registration_is_ignored():
    from core import end_signal
    signal = end_signal.EndSignal(0)               # no channel: nothing installed
    event = signal.fired
    key = 987654321
    with end_signal._LOCK:
        end_signal._EVENTS[key] = event
    end_signal._on_end(0, 0, 0, key)
    assert event.is_set()
    event.clear()
    with end_signal._LOCK:
        end_signal._EVENTS.pop(key)
    end_signal._on_end(0, 0, 0, key)               # closed: the late call changes nothing
    end_signal._on_end(0, 0, 0, None)              # BASS gave no user value
    end_signal._on_end(0, 0, 0, 424242)            # a number never registered
    assert not event.is_set()


def test_a_callback_racing_with_close_never_raises_or_leaks():
    import threading
    from core import end_signal
    errors = []
    stop = threading.Event()

    def hammer(key):
        while not stop.is_set():
            try:
                end_signal._on_end(0, 0, 0, key)
            except Exception as exc:               # must never happen
                errors.append(exc)

    keys = list(range(5_000_000, 5_000_050))
    threads = [threading.Thread(target=hammer, args=(k,)) for k in keys[:4]]
    for thread in threads:
        thread.start()
    try:
        for key in keys:
            event = threading.Event()
            with end_signal._LOCK:
                end_signal._EVENTS[key] = event
            with end_signal._LOCK:
                end_signal._EVENTS.pop(key, None)
    finally:
        stop.set()
        for thread in threads:
            thread.join()
    assert errors == [] and all(k not in end_signal._EVENTS for k in keys)


def test_after_the_device_was_freed_no_sync_is_removed_for_a_dead_channel(monkeypatch):
    from core import end_signal
    removed = []
    signal = end_signal.EndSignal(0)
    signal._key, signal._sync, signal.installed = 777001, 5, True
    with end_signal._LOCK:
        end_signal._EVENTS[777001] = signal.fired
    end_signal.channels_freed()                        # BASS_Free is about to run
    monkeypatch.setattr("sound_lib.external.pybass.BASS_ChannelRemoveSync",
                        lambda h, s: removed.append((h, s)), raising=False)
    signal.close()
    assert removed == [] and end_signal.live_count() == 0


def test_a_live_channel_has_its_sync_removed_exactly_once(monkeypatch):
    from core import end_signal
    removed = []
    signal = end_signal.EndSignal(0)
    signal._key, signal._sync, signal.installed = 777002, 6, True
    signal._generation = end_signal._GENERATION
    with end_signal._LOCK:
        end_signal._EVENTS[777002] = signal.fired
    monkeypatch.setattr("sound_lib.external.pybass.BASS_ChannelRemoveSync",
                        lambda h, s: removed.append((h, s)), raising=False)
    signal.close(); signal.close()
    assert removed == [(0, 6)]


def test_stop_closes_the_signal_before_the_stream_is_stopped_and_dropped():
    import inspect
    from ui.conversation_panel import audio_playback
    source = inspect.getsource(audio_playback.AudioPlaybackMixin._stop_audio) if hasattr(audio_playback, "AudioPlaybackMixin") else ""
    if source:
        assert source.index("close_signal(") < source.index("self._audio_stream.stop()")
