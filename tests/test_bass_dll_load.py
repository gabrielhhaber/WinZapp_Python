"""sound_lib must load BASS from the shipped lib/ folder, not its own.

sound_lib loads bass.dll and every pybass_* plugin from its package
folder (_internal/sound_lib/lib/x64 in the frozen app), where the
2.4.16 core from 2021 lives. With that core the updated bassopus
2.4.3.4 loads and registers *.opus, yet stream creation fails with
error 41 and voice notes fall back to ffmpeg->WAV, where the
background noise chops in pauses. sound_system therefore redirects
sound_lib.external.paths to the staging lib/ folder (bass.dll 2.4.18
from client/lib) before importing sound_lib, and logs the loaded
BASS version so a user log can prove which core ran.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "client/core/sound_system.py").read_text(encoding="utf-8")


def test_redirect_runs_before_sound_lib_import():
    redirect = SOURCE.index("_prefer_bundled_bass_dlls()")
    assert redirect < SOURCE.index("import sound_lib, sound_lib.output")


def test_redirect_registers_paths_module():
    # Importing sound_lib.external.paths normally would run that
    # package's __init__ and load the old DLLs first; the module must
    # be pre-registered in sys.modules instead.
    assert "sys.modules['sound_lib.external.paths'] = paths" in SOURCE
    assert "paths.x64_path = lib_dir" in SOURCE


def test_bass_version_is_logged_on_start():
    assert "BASS_GetVersion" in SOURCE
    assert "[sound_system] BASS version=" in SOURCE
