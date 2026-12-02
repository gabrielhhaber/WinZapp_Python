"""BASS refusing the default device must not end the launch.

After a cable or port reshuffle BASS_Init answered error 3 ("can't find a
free/valid driver") and WinZapp died with a fatal startup dialog although
audio devices were plugged in. The output is now opened through
SoundSystem._create_output(): default, then the other device numbers, then
device 0 ("no sound"), announced once the UI is up.
"""

import core.sound_system as sound_system_module
from core.sound_system import SoundSystem


class _BassError(Exception):
    pass


def _factory(working, opened):
    def make(device=-1):
        opened.append(device)
        if device not in working:
            raise _BassError("3, can't find a free/valid driver")
        return ("output", device)

    return make


def _system():
    return SoundSystem.__new__(SoundSystem)


def test_default_device_is_used_when_it_works():
    opened = []
    output, silent = _system()._create_output(_factory({-1}, opened))
    assert (output, silent) == (("output", -1), False)
    assert opened == [-1]


def test_another_device_is_used_when_the_default_fails():
    opened = []
    output, silent = _system()._create_output(_factory({3}, opened))
    assert (output, silent) == (("output", 3), False)
    assert opened == [-1, 1, 2, 3]


def test_no_sound_device_is_the_last_resort():
    opened = []
    output, silent = _system()._create_output(_factory({0}, opened))
    assert (output, silent) == (("output", 0), True)
    assert opened[0] == -1 and opened[-1] == 0


def test_error_is_raised_only_when_even_no_sound_fails():
    try:
        _system()._create_output(_factory(set(), []))
    except _BassError:
        return
    raise AssertionError("expected the final BASS error")


def test_silent_start_is_announced_through_the_screen_reader(monkeypatch):
    spoken = []

    class _Wx:
        @staticmethod
        def CallAfter(fn, *a, **k):
            fn(*a, **k)

    class _I18n:
        @staticmethod
        def t(key):
            return key

    class _Speech:
        @staticmethod
        def output(text, **_o):
            spoken.append(text)

    class _Main:
        background_mode = False
        i18n = _I18n()
        speak_output = _Speech()

    monkeypatch.setattr(sound_system_module, "wx", _Wx)
    system = _system()
    system.main_window = _Main()
    system._announce_no_sound_fallback()
    assert spoken == ["audio_no_device_started_silent"]
