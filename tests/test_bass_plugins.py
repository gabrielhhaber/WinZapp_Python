"""core/bass_plugins.py: WinZapp's bassopus.dll decodes, not the older copy
sound_lib registers at import (BASS asks plugins in registration order).

Measured before the fix, with a decode-only stream (no window, no device):
BASS_ChannelGetInfo().plugin was sound_lib's 2.4.2 handle with the 2.4.3
plugin loaded too. Fake plugin tables here; no BASS is loaded.
"""

import ctypes

from core import bass_plugins
from core.bass_plugins import (
    BASS_CTYPE_STREAM_OPUS, BASS_ERROR_ALREADY, handles_declaring,
    loaded_plugin_handle, retire_other_opus_plugins)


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


def test_sound_system_retires_it_right_after_loading_ours(monkeypatch):
    from core import sound_system
    calls = []

    class _Stub:
        def _create_output(self):
            return object(), False

        def _load_bass_plugin(self, name, ctype=None):
            calls.append((name, ctype))
            if name == "bassopus.dll":
                self._last_plugin_handle = 7
                return True
            return name == "bass_aac.dll"

    _Stub._log_bass_version = staticmethod(lambda: None)
    monkeypatch.setattr(sound_system, "retire_other_opus_plugins",
                        lambda keep: calls.append(("retire", keep)))
    sound_system.SoundSystem.start(_Stub())
    assert calls == [("bassopus.dll", BASS_CTYPE_STREAM_OPUS), ("retire", 7),
                     ("bass_aac.dll", bass_plugins.BASS_CTYPE_STREAM_AAC)]
    assert bass_plugins.MIN_HANDLES_SCANNED >= 16


# --- loaded_plugin_handle: reading a BASS_PluginLoad answer -----------------

def test_a_new_handle_is_ours():
    assert loaded_plugin_handle(5, 0, BASS_CTYPE_STREAM_OPUS, _registry(SOUND_LIB)) == (True, 5)


def test_already_registered_is_loaded_and_its_handle_found_by_format():
    # The installer app: sound_lib registered lib/bassopus.dll itself, so
    # loading the same file answers BASS_ERROR_ALREADY. It is not a failure.
    plugins = {1: [0x10301], 4: [BASS_CTYPE_STREAM_OPUS]}
    assert loaded_plugin_handle(0, BASS_ERROR_ALREADY, BASS_CTYPE_STREAM_OPUS,
                                _registry(plugins)) == (True, 4)


def test_already_registered_with_several_candidates_keeps_the_handle_unknown():
    assert loaded_plugin_handle(0, BASS_ERROR_ALREADY, BASS_CTYPE_STREAM_OPUS,
                                _registry(SOUND_LIB)) == (True, 0)


def test_already_registered_without_a_format_to_look_for():
    assert loaded_plugin_handle(0, BASS_ERROR_ALREADY, None, _registry(SOUND_LIB)) == (True, 0)


def test_any_other_error_is_not_loaded():
    assert loaded_plugin_handle(0, 2, BASS_CTYPE_STREAM_OPUS, _registry(SOUND_LIB)) == (False, 0)
    assert loaded_plugin_handle(0, "?", BASS_CTYPE_STREAM_OPUS, _registry(SOUND_LIB)) == (False, 0)
