"""Sound.play says whether the audio engine took the sound, and does not lose it
to a device that was just rebuilt."""

import logging

import pytest

from core import sound_system


class _Engine:
    """The sound_lib stream base class and the stream a retry opens."""

    opened = []
    fail_base = True

    def __init__(self, *args, **kwargs):
        self.file = kwargs.get("file")
        _Engine.opened.append(self.file)

    def stop(self):
        pass

    def play(self, restart=False):
        if _Engine.fail_base:
            raise RuntimeError("invalid handle")


class _System(sound_system.SoundSystem):
    """The real holding methods on a stub with no audio engine behind it."""

    def __init__(self, recovered, retry_works=True):
        self._effects_device = None
        self.recovered = recovered
        self.main_window = type("W", (), {"settings": {}})()
        self.sound_dir = ""
        self.retry_works = retry_works

    def handle_playback_failure(self):
        return self.recovered


@pytest.fixture
def sound(monkeypatch):
    _Engine.opened = []
    _Engine.fail_base = True

    class Fake(sound_system.Sound):
        pass

    monkeypatch.setattr(sound_system.Sound.__mro__[1], "play", _Engine.play, raising=False)
    monkeypatch.setattr(sound_system.Sound.__mro__[1], "stop", _Engine.stop, raising=False)

    def make(recovered, retry_works=True):
        obj = object.__new__(sound_system.Sound)
        obj.sound_system = _System(recovered, retry_works)
        obj.file = "x.ogg"
        obj.event_key = None
        obj.pack_id = None
        obj.allow_device_recovery = True
        retry = type("Retry", (), {
            "__init__": lambda self, file=None: None,
            "play": lambda self: None if retry_works else (_ for _ in ()).throw(RuntimeError("dead")),
        })
        monkeypatch.setattr(sound_system.stream, "FileStream", retry)
        return obj

    return make


def test_a_sound_the_engine_accepts_reports_true(sound):
    _Engine.fail_base = False
    assert sound(recovered=False).play() is True


def test_a_failed_play_is_logged_and_replayed_on_a_new_stream_after_a_recovery(sound, caplog):
    with caplog.at_level(logging.INFO):
        assert sound(recovered=True).play() is True
    assert "PLAY_FAILED RuntimeError" in caplog.text


def test_inside_the_recovery_cooldown_the_sound_is_still_replayed(sound):
    """Recovery refused (it ran a moment ago): the new stream is opened anyway."""
    assert sound(recovered=False).play() is True


def test_when_even_the_new_stream_fails_it_says_so(sound, caplog):
    with caplog.at_level(logging.INFO):
        assert sound(recovered=True, retry_works=False).play() is False
    assert "PLAY_RETRY_FAILED" in caplog.text


def test_a_request_owned_stream_is_not_recovered_behind_its_owners_back(sound):
    obj = sound(recovered=True)
    obj.allow_device_recovery = False
    assert obj.play() is False


def test_the_replacement_stream_is_held_so_it_is_not_freed_with_the_call(sound, monkeypatch):
    """sound_lib frees a channel when its object is collected: dropping the
    stream at the end of play() would cut the sound off at once."""
    made = []

    class Retry:
        def __init__(self, file=None):
            made.append(self)

        def play(self):
            pass

    obj = sound(recovered=True)
    monkeypatch.setattr(sound_system.stream, "FileStream", Retry)
    obj.play()
    assert obj.sound_system._retry_stream is made[0]


class _Held:
    def __init__(self, fail=False):
        self.freed = 0
        self.fail = fail

    def free(self):
        self.freed += 1
        if self.fail:
            raise RuntimeError("invalid handle")


def test_a_newer_replacement_stream_frees_the_older_one_so_at_most_one_is_held():
    system = sound_system.SoundSystem.__new__(sound_system.SoundSystem)
    first, second = _Held(), _Held()
    system.hold_retry_stream(first)
    system.hold_retry_stream(second)
    assert (first.freed, second.freed) == (1, 0) and system._retry_stream is second


def test_releasing_frees_the_stream_once_and_a_dead_handle_is_harmless():
    system = sound_system.SoundSystem.__new__(sound_system.SoundSystem)
    held = _Held(fail=True)
    system.hold_retry_stream(held)
    system.release_retry_stream()
    system.release_retry_stream()
    assert held.freed == 1 and system._retry_stream is None


def test_reinitialising_the_output_device_frees_the_held_stream_before_bass(monkeypatch):
    """BASS_Free() ends every stream: the held one is let go first, once."""
    import sound_lib.external.pybass as pybass
    monkeypatch.setattr(pybass, "BASS_SetDevice", lambda device: True)
    order = []
    held = _Held()
    held.free = lambda: order.append("held")
    output = type("Out", (), {
        "free": lambda self: order.append("bass_free"),
        "init_device": lambda self, device=-1: order.append("init"),
    })()
    system = sound_system.SoundSystem.__new__(sound_system.SoundSystem)
    system.output = output
    monkeypatch.setattr(system, "_output_device_is_healthy", lambda device: False)
    system.hold_retry_stream(held)
    assert system._reinit_output_device(3) is True
    assert order == ["held", "bass_free", "init"] and system._retry_stream is None


class _Stream:
    """A stream with a handle, as sound_lib has: __del__ frees the handle again."""

    def __init__(self, playing=True):
        self.handle = 7
        self.playing = playing
        self.freed_handles = []

    @property
    def is_playing(self):
        return self.playing

    def free(self):
        self.freed_handles.append(self.handle)

    def collected(self):
        """What Channel.__del__ does once the object is collected."""
        self.free()


def test_the_handle_is_zeroed_after_the_free_so_collection_cannot_free_it_again():
    system = sound_system.SoundSystem.__new__(sound_system.SoundSystem)
    held = _Stream()
    system.hold_retry_stream(held)
    system.release_retry_stream()
    held.collected()
    assert held.freed_handles == [7, 0]       # the second one is BASS_ChannelFree(0)


def test_a_failing_free_still_zeroes_the_handle():
    held = _Stream()
    held.free = lambda: (_ for _ in ()).throw(RuntimeError("invalid handle"))
    sound_system.SoundSystem._free_once(held)
    assert held.handle == 0


def test_a_stream_that_finished_playing_is_freed_at_the_next_sound():
    system = sound_system.SoundSystem.__new__(sound_system.SoundSystem)
    held = _Stream(playing=False)
    system.hold_retry_stream(held)
    system.release_finished_retry_stream()
    system.release_finished_retry_stream()
    assert held.freed_handles == [7] and system._retry_stream is None


def test_a_stream_still_playing_is_kept():
    system = sound_system.SoundSystem.__new__(sound_system.SoundSystem)
    held = _Stream(playing=True)
    system.hold_retry_stream(held)
    system.release_finished_retry_stream()
    assert held.freed_handles == [] and system._retry_stream is held


def test_a_finished_stream_replaced_meanwhile_is_not_freed_by_the_late_check():
    """The slot changed between the check and the take: only the owner frees."""
    system = sound_system.SoundSystem.__new__(sound_system.SoundSystem)
    old, new = _Stream(playing=False), _Stream(playing=True)
    system.hold_retry_stream(old)
    system.hold_retry_stream(new)
    assert system._take_retry_stream(only_if=old) is None
    assert new.freed_handles == [] and system._retry_stream is new


def test_a_replacement_stream_that_cannot_play_is_freed_once(sound, monkeypatch):
    made = []

    class Retry(_Stream):
        def __init__(self, file=None):
            super().__init__()
            made.append(self)

        def play(self):
            raise RuntimeError("dead")

    monkeypatch.setattr(sound_system.stream, "FileStream", Retry)
    obj = sound(recovered=True)
    monkeypatch.setattr(sound_system.stream, "FileStream", Retry)
    assert obj.play() is False
    assert made[0].freed_handles == [7] and made[0].handle == 0
    assert obj.sound_system._retry_stream is None


def test_every_stream_is_freed_exactly_once_under_concurrent_holds_and_releases():
    """GUI replays, the device change and the shutdown thread at the same time."""
    import threading
    system = sound_system.SoundSystem.__new__(sound_system.SoundSystem)
    created, guard = [], threading.Lock()

    def replay():
        for _ in range(200):
            fresh = _Stream(playing=False)
            with guard:
                created.append(fresh)
            system.hold_retry_stream(fresh)
            system.release_finished_retry_stream()

    def shutdown():
        for _ in range(200):
            system.release_retry_stream()

    threads = [threading.Thread(target=replay) for _ in range(4)]
    threads += [threading.Thread(target=shutdown) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads)
    system.release_retry_stream()
    assert len(created) == 800
    assert all(stream.freed_handles == [7] for stream in created)
    assert system._retry_stream is None
