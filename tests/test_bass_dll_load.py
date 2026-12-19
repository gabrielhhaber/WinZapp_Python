"""The installer app points sound_lib at the shipped lib/ folder.

There build.py stages sound_lib's DLL set with client/lib's bass.dll (2.4.18)
and bassopus.dll (2.4.3) over it, and sound_system redirects
sound_lib.external.paths to that folder before sound_lib loads a DLL. A source
checkout and the onefile build keep sound_lib's own DLLs. The redirect runs
before logging is configured, so it returns its outcome for start() to log.
"""

import sys
from pathlib import Path

import pytest

from core import sound_system

PATHS = "sound_lib.external.paths"
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def frozen_app(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "WinZapp.exe"))
    # The redirect replaces the module in sys.modules; put the real one back.
    monkeypatch.setitem(sys.modules, PATHS, sys.modules[PATHS])
    lib = tmp_path / "lib"
    lib.mkdir()
    return lib


def test_a_full_lib_folder_takes_over_sound_libs_dlls(frozen_app):
    (frozen_app / "bass.dll").write_bytes(b"")
    (frozen_app / "bass_fx.dll").write_bytes(b"")
    original = sys.modules[PATHS]
    note = sound_system._prefer_bundled_bass_dlls()
    paths = sys.modules[PATHS]
    assert paths is not original
    assert paths.x64_path == paths.x86_path == str(frozen_app)
    assert note == f"sound_lib DLLs redirected to {frozen_app}"


def test_a_lib_folder_without_bass_fx_is_left_alone(frozen_app):
    (frozen_app / "bass.dll").write_bytes(b"")
    original = sys.modules[PATHS]
    assert sound_system._prefer_bundled_bass_dlls() is None
    assert sys.modules[PATHS] is original


def test_a_source_run_is_left_alone(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    original = sys.modules[PATHS]
    assert sound_system._prefer_bundled_bass_dlls() is None
    assert sys.modules[PATHS] is original


def test_the_redirect_runs_before_sound_lib_is_imported():
    source = (ROOT / "client/core/sound_system.py").read_text(encoding="utf-8")
    assert (source.index("_BASS_REDIRECT_NOTE = _prefer_bundled_bass_dlls()")
            < source.index("import sound_lib, sound_lib.output"))
