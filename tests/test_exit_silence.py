"""A confirmed exit stops the sound at once, not after the teardown.

Reported live: a voice message kept playing for 5 to 10 seconds after Ctrl+Q,
because the window was hidden at once but nothing stopped the audio until the
process ended. Every way out now calls silence_for_exit() first."""

import sys
import threading
import time
from types import SimpleNamespace

import pytest

from main_window import exit_silence
from main_window import window_chrome, window_lifecycle
from main_window.exit_silence import exit_requested, silence_for_exit


class _Sound:
    def __init__(self):
        self.calls = 0

    def silence_for_exit(self):
        self.calls += 1


class _Panel:
    def __init__(self):
        self.stopped = []

    def _stop_audio(self):
        self.stopped.append("audio")

    def _hide_all_media_controls(self):
        self.stopped.append("media")


def _window(**extra):
    audit = []
    window = SimpleNamespace(sound_system=_Sound(), conversations_panel=_Panel(),
                             _shutdown_audit=audit.append, audit=audit, **extra)
    return window


def test_silence_stops_the_engine_and_the_panel_once(monkeypatch):
    queued = []
    monkeypatch.setattr(exit_silence.wx, "CallAfter", lambda fn, *a: queued.append((fn, a)))
    window = _window()
    assert not exit_requested(window)
    assert silence_for_exit(window) is True
    assert exit_requested(window)
    assert window.sound_system.calls == 1
    assert window.conversations_panel.stopped == []         # after the caller's next step, not before it
    for fn, args in queued:
        fn(*args)
    assert window.conversations_panel.stopped == ["audio", "media"]
    assert len(window.audit) == 1 and "ms after the exit was confirmed" in window.audit[0]
    assert silence_for_exit(window) is False        # idempotent: the second path does nothing
    assert window.sound_system.calls == 1 and len(window.audit) == 1


def test_a_failing_engine_or_panel_does_not_stop_the_exit(monkeypatch):
    monkeypatch.setattr(exit_silence.wx, "CallAfter", lambda fn, *a: fn(*a))
    window = _window()
    window.sound_system.silence_for_exit = lambda: 1 / 0
    window.conversations_panel._stop_audio = lambda: 1 / 0
    assert silence_for_exit(window) is True
    assert exit_requested(window)
    assert window.conversations_panel.stopped == ["media"]      # the next step still ran


def test_two_threads_silence_once():
    window = _window()
    results = []
    gate = threading.Barrier(4)

    def run():
        gate.wait()
        results.append(silence_for_exit(window))

    threads = [threading.Thread(target=run) for _ in range(4)]
    [t.start() for t in threads]
    [t.join(5) for t in threads]
    assert results.count(True) == 1 and window.sound_system.calls == 1


def test_a_window_without_audio_still_exits():
    assert silence_for_exit(SimpleNamespace()) is True


# -- the sound system -------------------------------------------------------

def test_the_sound_system_stops_bass_and_refuses_new_sounds(monkeypatch):
    from core import sound_system as ss

    log = []
    current = [1]
    devices = {1: 0x1, 2: 0x1, 3: 0}                        # flags: BASS_DEVICE_INIT is 1; 3 is not initialised

    import ctypes

    class Info(ctypes.Structure):
        _fields_ = [("flags", ctypes.c_uint)]

    def get_info(device, ref):
        if device not in devices:
            return 0
        ref._obj.flags = devices[device]
        return 1

    def set_device(device):
        current[0] = device
        log.append(("set", device))
        return 1

    fake = SimpleNamespace(
        BASS_DEVICEINFO=Info, BASS_DEVICE_INIT=1, BASS_GetDevice=lambda: current[0],
        BASS_GetDeviceInfo=get_info, BASS_SetDevice=set_device,
        BASS_Stop=lambda: log.append(("stop", current[0])) or 1)
    import sound_lib.external as external
    monkeypatch.setattr(external, "pybass", fake, raising=False)
    system = ss.SoundSystem.__new__(ss.SoundSystem)
    assert system.silenced is False
    system.silence_for_exit()
    stopped = [d for kind, d in log if kind == "stop"]
    assert 1 in stopped and 2 in stopped and 3 not in stopped   # every initialised device, no other
    assert current[0] == 1 and system.silenced is True          # the thread's own device is put back
    assert system.handle_playback_failure() is False        # must not reopen the device
    sound = ss.Sound.__new__(ss.Sound)
    sound.sound_system = system
    assert sound.play() is False                            # and nothing new starts


def test_a_voice_message_does_not_start_after_the_exit_was_confirmed():
    from ui.conversation_panel.audio_playback import AudioPlaybackMixin

    panel = SimpleNamespace(main_window=SimpleNamespace(_exit_requested=True))
    panel._announce_audio_failure = lambda: pytest.fail("it must not even look at the file")
    assert AudioPlaybackMixin._play_audio(panel, "m1", 3, "no-such-file.ogg") is None


# -- the ways out -----------------------------------------------------------

def test_the_exit_menu_silences_only_after_the_confirmation(monkeypatch):
    events = []
    monkeypatch.setattr(window_chrome, "silence_for_exit", lambda w: events.append("silence"))
    monkeypatch.setattr(window_lifecycle, "_arm_hard_exit", lambda *a, **k: None)   # never a real timer
    monkeypatch.setattr(window_chrome.threading, "Thread",
                        lambda **k: SimpleNamespace(start=lambda: events.append("peers thread")))
    # exit_other_accounts.py asks the other accounts first; it has its own tests
    monkeypatch.setattr(window_chrome, "ask_about_other_accounts", lambda w, go_on: False)
    window = SimpleNamespace(_update_checker=None, global_dir="g", account_id="a",
                             Hide=lambda: events.append("hide"),
                             real_exit=lambda: events.append("real_exit"))
    monkeypatch.setattr(window_chrome, "confirm_exit_with_unsent", lambda w: False)
    window_chrome.WindowChromeMixin.quit_all_accounts(window)
    assert events == []                                    # declined: the app stays as it was, silent or not
    monkeypatch.setattr(window_chrome, "confirm_exit_with_unsent", lambda w: True)
    window_chrome.WindowChromeMixin.quit_all_accounts(window)
    assert events == ["silence", "hide", "peers thread"]


def test_real_exit_silences_first(monkeypatch):
    events = []
    monkeypatch.setattr(window_lifecycle, "silence_for_exit", lambda w: events.append("silence"))
    monkeypatch.setattr(window_lifecycle, "_arm_hard_exit", lambda *a, **k: events.append("armed"))
    monkeypatch.setattr(window_lifecycle.threading, "Thread",
                        lambda **k: SimpleNamespace(start=lambda: events.append("teardown thread")))
    window = SimpleNamespace(conversations_panel=None, _incremental_controller=None,
                             _QUIT_HARD_DEADLINE_SECONDS=150.0,
                             Hide=lambda: events.append("hide"))
    window_lifecycle.WindowLifecycleMixin.real_exit(window)
    assert events[0] == "silence" and events.index("silence") < events.index("hide")


@pytest.mark.skipif(sys.platform != "win32", reason="BASS is bundled for Windows")
def test_bass_really_stops_every_stream_in_well_under_a_millisecond_budget(tmp_path):
    """The silent 'no sound' device (0) plays nothing audible: a real stream is
    started, silenced, and cannot be started again. Skipped where BASS cannot
    be initialised."""
    pytest.importorskip("sound_lib")
    import math
    import struct
    import wave

    import core.sound_system  # noqa: F401  (puts the bundled BASS first)
    from sound_lib.external import pybass as bass
    import sound_lib.stream as stream

    if not bass.BASS_Init(0, 44100, 0, 0, None):
        pytest.skip("BASS cannot start on the no-sound device here")
    try:
        path = tmp_path / "tone.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 20))) for i in range(44100 * 5)))
        playing = stream.FileStream(file=str(path))
        assert bass.BASS_ChannelPlay(playing.handle, False)
        assert bass.BASS_ChannelIsActive(playing.handle) == bass.BASS_ACTIVE_PLAYING
        system = SimpleNamespace(silenced=False)
        started = time.perf_counter()
        from core import sound_system as ss
        ss.SoundSystem.silence_for_exit(system)
        elapsed = time.perf_counter() - started
        assert bass.BASS_ChannelIsActive(playing.handle) != bass.BASS_ACTIVE_PLAYING
        assert not bass.BASS_ChannelPlay(playing.handle, False)      # and it stays silent
        assert elapsed < 0.05, elapsed
    finally:
        bass.BASS_Free()


def test_the_update_install_prompt_comes_before_the_silence(monkeypatch):
    """Cancelling the install must leave a running app with its sound."""
    events = []
    monkeypatch.setattr(window_chrome, "silence_for_exit", lambda w: events.append("silence"))
    monkeypatch.setattr(window_chrome, "confirm_exit_with_unsent", lambda w: True)
    checker = SimpleNamespace(install_staged_on_exit=lambda: events.append("install") or True)
    monkeypatch.setattr(window_chrome, "ask_about_other_accounts", lambda w, go_on: False)
    window = SimpleNamespace(_update_checker=checker, global_dir="g", account_id="a")
    window_chrome.WindowChromeMixin.quit_all_accounts(window)
    assert events == ["install"]


def test_a_windows_shutdown_that_can_still_be_cancelled_keeps_the_sound(monkeypatch):
    from main_window import session_lifecycle
    events = []
    monkeypatch.setattr(session_lifecycle, "silence_for_exit", lambda w: events.append("silence"))
    monkeypatch.setattr(session_lifecycle, "stop_typing_sound", lambda w: None)

    window = SimpleNamespace(_teardown_started_lock=threading.Lock(),
                             _shutting_down=True)
    for phase, expected in (("WM_QUERYENDSESSION", []), ("WM_ENDSESSION", ["silence"])):
        events.clear()
        try:
            session_lifecycle.SessionLifecycleMixin._run_windows_session_teardown(window, phase)
        except Exception:
            pass          # the rest of the teardown needs a real window; only the silence matters
        assert events == expected, phase


def test_a_silenced_sound_system_does_not_bring_the_output_back():
    from core import sound_system as ss
    system = SimpleNamespace(silenced=True)
    assert ss.SoundSystem._reinit_output_device(system, 0, force=True) is False


def test_phases_are_audited_from_the_confirmation_only():
    from main_window.exit_silence import exit_phase
    lines = []
    window = SimpleNamespace(_shutdown_audit=lines.append)
    exit_phase(window, "before")                     # no exit confirmed yet: silent
    assert lines == []
    silence_for_exit(window)
    exit_phase(window, "database closed")
    assert lines[-1].startswith("[shutdown] phase database closed +")


def test_a_video_prepared_after_the_exit_was_confirmed_never_starts(tmp_path):
    from ui.conversation_panel.media_files import MediaFilesMixin
    path = tmp_path / "winzapp-video-x.mp4"
    path.write_bytes(b"x")
    panel = SimpleNamespace(main_window=SimpleNamespace(_exit_requested=True),
                            _video_player=SimpleNamespace(
                                load_and_play=lambda *a, **k: pytest.fail("started")))
    assert MediaFilesMixin._start_video_playback(panel, str(path), 1.0, "m1") is None
    assert not path.exists()


def test_a_prepared_voice_file_delivered_after_the_exit_is_dropped():
    from ui.conversation_panel.audio_playback import AudioPlaybackMixin
    panel = SimpleNamespace(_audio_prepare_token=3,
                            main_window=SimpleNamespace(_shutting_down=False, _exit_requested=True))
    assert AudioPlaybackMixin._audio_job_is_current(panel, {"token": 3}) is False
    panel.main_window._exit_requested = False
    assert AudioPlaybackMixin._audio_job_is_current(panel, {"token": 3}) is True


def test_the_call_audio_stops_before_any_step_that_waits_for_the_ui():
    """Ringing and the other person's voice are cut before the storage runtime, the
    presence timers and the dialogs (UI hops that can wait up to 5 s each)."""
    from tests.test_exit_closes_calls import run_teardown_order
    order = run_teardown_order()
    assert order.index("call audio") < order.index("queue") < order.index("wpp")
    assert order.index("call audio") < order.index("presence")
    assert order.count("call audio") == 1


class TestSoundPlayAfterSilence:
    """Sound.play reads `silenced` with a default only for stand-ins: a Sound
    without any sound system still fails loudly, and a silenced real system
    refuses the sound."""

    def _sound(self, system):
        from core import sound_system
        sound = sound_system.Sound.__new__(sound_system.Sound)
        sound.sound_system = system
        sound.event_key = sound.pack_id = None
        sound.allow_device_recovery = False
        return sound_system, sound

    def test_a_silenced_system_refuses_to_play(self):
        from types import SimpleNamespace
        module, sound = self._sound(SimpleNamespace(silenced=True))
        assert module.Sound.play(sound) is False

    def test_a_sound_without_a_system_still_reports_the_failure(self, caplog):
        module, sound = self._sound(None)
        module.Sound.play(sound)
        assert "PLAY_FAILED AttributeError" in caplog.text

    def test_the_real_system_starts_not_silenced(self):
        from core.sound_system import SoundSystem
        assert SoundSystem.silenced is False
