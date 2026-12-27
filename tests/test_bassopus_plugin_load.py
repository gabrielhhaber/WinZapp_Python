"""SoundSystem._load_bass_plugin registers a plugin with sound_lib's own core.

sound_lib opens every stream on sound_lib.main.bass_module. Loading a bass.dll
by path next to the plugin gave a second, never-initialised core whenever that
file was not the one sound_lib had loaded (client/lib/bass.dll in a source
run): the updated bassopus landed there, sound_lib's 2.4.2 kept decoding, and
the log said all was well. A fake core stands in for BASS here; the plugin
"DLL" in tmp_path is not a real DLL, so nothing native is loaded.
"""

import ctypes
import types

import pytest

from core import sound_system
from core.bass_plugins import BASS_CTYPE_STREAM_OPUS, BASS_ERROR_ALREADY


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
            return ctypes.POINTER(_Info)()
        return ctypes.pointer(kept[handle][1])
    return get_info


class _Call:
    """A ctypes function look-alike: accepts restype/argtypes, records calls."""

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return self.answer


class _Core:
    def __init__(self, handle, error=0):
        self.BASS_PluginLoad = _Call(handle)
        self.BASS_ErrorGetCode = _Call(error)


@pytest.fixture
def lib_dir(tmp_path):
    # A bass.dll beside the plugin must not become the core it is loaded on.
    (tmp_path / "bass.dll").write_bytes(b"not a dll")
    (tmp_path / "bassopus.dll").write_bytes(b"not a dll")
    return tmp_path


def _system(lib_dir):
    system = object.__new__(sound_system.SoundSystem)
    system._plugin_candidate_dirs = lambda: [str(lib_dir)]
    return system


def _use_core(monkeypatch, core, plugins=None):
    monkeypatch.setattr(sound_system, "_bass_main", types.SimpleNamespace(
        bass_module=core, BASS_PluginGetInfo=_registry(plugins or {})))


def test_the_plugin_goes_to_sound_libs_core_by_full_path(monkeypatch, lib_dir):
    core = _Core(handle=5)
    _use_core(monkeypatch, core)
    system = _system(lib_dir)
    assert system._load_bass_plugin("bassopus.dll", BASS_CTYPE_STREAM_OPUS)
    assert core.BASS_PluginLoad.calls[0][0] == str(lib_dir / "bassopus.dll")
    assert system._last_plugin_handle == 5


def test_a_plugin_sound_lib_registered_first_counts_as_loaded(monkeypatch, lib_dir):
    core = _Core(handle=0, error=BASS_ERROR_ALREADY)
    _use_core(monkeypatch, core, {2: [0x10301], 6: [BASS_CTYPE_STREAM_OPUS]})
    system = _system(lib_dir)
    assert system._load_bass_plugin("bassopus.dll", BASS_CTYPE_STREAM_OPUS)
    assert system._last_plugin_handle == 6


def test_a_refused_plugin_is_not_loaded(monkeypatch, lib_dir):
    _use_core(monkeypatch, _Core(handle=0, error=2))
    assert not _system(lib_dir)._load_bass_plugin("bassopus.dll", BASS_CTYPE_STREAM_OPUS)


def test_without_sound_libs_core_nothing_is_loaded(monkeypatch, lib_dir):
    monkeypatch.setattr(sound_system, "_bass_main", types.SimpleNamespace())
    assert not _system(lib_dir)._load_bass_plugin("bassopus.dll", BASS_CTYPE_STREAM_OPUS)
