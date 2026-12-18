"""core/bass_plugins.py: WinZapp's bassopus.dll decodes, not the older copy
sound_lib registers at import (BASS asks plugins in registration order).

Measured before the fix, with a decode-only stream (no window, no device):
BASS_ChannelGetInfo().plugin was sound_lib's 2.4.2 handle with the 2.4.3
plugin loaded too. Fake plugin tables here; no BASS is loaded.
"""

import ctypes
import inspect

from core import bass_plugins
from core.bass_plugins import (
    BASS_CTYPE_STREAM_OPUS, handles_declaring, retire_other_opus_plugins)


class _Form(ctypes.Structure):
    _fields_ = [("ctype", ctypes.c_ulong), ("name", ctypes.c_char_p), ("exts", ctypes.c_char_p)]


class _Info(ctypes.Structure):
    _fields_ = [("version", ctypes.c_ulong), ("formatc", ctypes.c_ulong),
                ("formats", ctypes.POINTER(_Form))]


def _registry(plugins):
    """{handle: [ctype, ...]} -> a BASS_PluginGetInfo look-alike."""
    kept = {}
    for handle, ctypes_ in plugins.items():
        forms = (_Form * len(ctypes_))(*[_Form(c, b"", b"") for c in ctypes_])
        kept[handle] = (forms, _Info(0, len(ctypes_), ctypes.cast(forms, ctypes.POINTER(_Form))))

    def get_info(handle):
        if handle not in kept:
            return ctypes.POINTER(_Info)()          # NULL: not a plugin
        return ctypes.pointer(kept[handle][1])
    return get_info


SOUND_LIB = {1: [BASS_CTYPE_STREAM_OPUS], 2: [0x10301], 3: [0x10b00], 7: [BASS_CTYPE_STREAM_OPUS]}


def test_finds_every_plugin_declaring_opus():
    assert handles_declaring(BASS_CTYPE_STREAM_OPUS, _registry(SOUND_LIB), 64) == [1, 7]


def test_frees_the_other_opus_plugin_and_keeps_ours_and_the_rest():
    freed_calls = []
    freed = retire_other_opus_plugins(
        7, get_info=_registry(SOUND_LIB), free=lambda h: freed_calls.append(h) or True)
    assert freed == [1] and freed_calls == [1]


def test_nothing_to_do_without_our_handle():
    assert retire_other_opus_plugins(0, get_info=_registry(SOUND_LIB),
                                     free=lambda h: True) == []


def test_a_refused_free_is_not_reported_as_freed():
    assert retire_other_opus_plugins(7, get_info=_registry(SOUND_LIB),
                                     free=lambda h: False) == []


def test_a_handle_above_the_default_scan_is_still_searched():
    plugins = {90: [BASS_CTYPE_STREAM_OPUS], 100: [BASS_CTYPE_STREAM_OPUS]}
    freed = retire_other_opus_plugins(100, get_info=_registry(plugins), free=lambda h: True)
    assert freed == [90]


def test_sound_system_retires_it_right_after_loading_ours():
    from core import sound_system
    start = inspect.getsource(sound_system.SoundSystem.start)
    load = start.index("opus_loaded = self._load_bass_plugin('bassopus.dll')")
    retire = start.index("retire_other_opus_plugins(")
    assert load < retire < start.index("bass_aac.dll")
    loader = inspect.getsource(sound_system.SoundSystem._load_bass_plugin)
    assert "self._last_plugin_handle = handle" in loader
    assert bass_plugins.MIN_HANDLES_SCANNED >= 16
