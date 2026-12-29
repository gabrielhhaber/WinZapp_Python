"""Load BASS plugins and locate ffmpeg on Linux.

SoundSystem._load_bass_plugin() looks for Windows .dll files and preloads
them with ctypes.WinDLL, which does not exist on Linux. This maps the plugin
names onto Linux .so builds (bundled in linux/lib, /app/lib inside Flatpak,
or system library paths) and loads them through sound_lib's own BASS handle.
"""

import ctypes
import ctypes.util
import logging
import os
import shutil
import sys

_SOS = {
    "bassopus.dll": ("libbassopus.so",),
    "bass_opus.dll": ("libbassopus.so",),
    "bassflac.dll": ("libbassflac.so",),
    "bassmix.dll": ("libbassmix.so",),
    "bass_aac.dll": ("libbass_aac.so", "libbass_aac.so.2"),
    "bassaac.dll": ("libbass_aac.so", "libbass_aac.so.2"),
    "bass_alac.dll": ("libbassalac.so",),
    "bassalac.dll": ("libbassalac.so",),
}


def lib_dirs():
    dirs = []
    if hasattr(sys, "_MEIPASS"):
        dirs.append(os.path.join(sys._MEIPASS, "lib"))
        dirs.append(os.path.join(sys._MEIPASS, "sound_lib", "lib", "x64"))
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dirs.append(os.path.join(here, "lib"))
    for sys_dir in ("/app/lib", "/usr/local/lib", "/usr/lib64", "/usr/lib"):
        if os.path.isdir(sys_dir):
            dirs.append(sys_dir)
    return dirs


def _candidate_paths(dll_name):
    names = _SOS.get(dll_name, ())
    seen = set()
    for d in lib_dirs():
        for name in names:
            p = os.path.join(d, name)
            if p not in seen and os.path.isfile(p):
                seen.add(p)
                yield p
    for name in names:
        short = name.removeprefix("lib").split(".so", 1)[0]
        found = ctypes.util.find_library(short)
        if found and found not in seen:
            seen.add(found)
            yield found


def _load_bass_plugin(self, dll_name, ctype=None):
    """Same signature as SoundSystem._load_bass_plugin."""
    if dll_name not in _SOS:
        return False
    from sound_lib.external import pybass
    bass = getattr(pybass, "bass_module", None)
    if bass is None:
        return False
    fn = bass.BASS_PluginLoad
    fn.restype = ctypes.c_ulong
    fn.argtypes = [ctypes.c_char_p, ctypes.c_ulong]
    for path in _candidate_paths(dll_name):
        handle = fn(os.fsencode(path), 0)
        if handle:
            logging.info("[sound_linux] BASS_PluginLoad OK: %s", path)
            return True
        logging.warning("[sound_linux] BASS_PluginLoad failed for %s (BASS error %s)",
                        path, pybass.BASS_ErrorGetCode())
    return False


def find_ffmpeg():
    """Find bundled ffmpeg (Flatpak /app/bin, bundle lib/), else system PATH."""
    for d in lib_dirs():
        path = os.path.join(d, "ffmpeg")
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return shutil.which("ffmpeg")


def install():
    from core import sound_system
    sound_system.SoundSystem._load_bass_plugin = _load_bass_plugin
    from main_window import sending
    sending.SendingMixin._find_api_ffmpeg = staticmethod(find_ffmpeg)
