"""The updated bassopus.dll must be the plugin BASS registers for .opus.

Importing sound_lib.external.pybassopus registers sound_lib's bundled
2.4.2 bassopus with BASS at import time; BASS then keeps that old plugin
even after client/lib/bassopus.dll (2.4.3) is loaded, voice notes fail
with error 41 and fall back to ffmpeg->WAV where the noise chops.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "client/core/sound_system.py").read_text(encoding="utf-8")


def test_pybassopus_is_never_imported():
    assert "import sound_lib.external.pybassopus" not in SOURCE
    assert "_pybassopus" not in SOURCE


def test_plugin_loads_by_full_path_first():
    assert "BASS_PluginLoad(dll_name.encode" not in SOURCE
    load = SOURCE.index("handle = BASS_PluginLoad(path, BASS_UNICODE)")
    assert load < SOURCE.index("BASS_PluginLoad OK")
