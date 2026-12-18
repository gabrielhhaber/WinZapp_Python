"""Voice-note temp files must use .opus so bassopus decodes them.

With a .ogg suffix BASS routes Ogg/Opus to its built-in Vorbis decoder,
rejects it with error 41, and playback falls back to ffmpeg->WAV, where
the background noise chops in pauses instead of staying continuous.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_conversation_voice_temp_uses_opus_extension():
    source = (ROOT / "client/ui/conversation_panel/audio_playback.py").read_text(
        encoding="utf-8"
    )
    assert 'actual_ext = ".opus" if b"OpusHead" in content[:64] else ".ogg"' in source


def test_status_audio_temp_uses_opus_extension():
    for rel in ("client/status_tab/status_media.py",
                "client/status_tab/status_dialogs.py"):
        source = (ROOT / rel).read_text(encoding="utf-8")
        assert 'else ".opus"' in source, rel
        assert 'else ".ogg"' not in source, rel


def test_plugin_formats_are_logged_on_load():
    source = (ROOT / "client/core/sound_system.py").read_text(encoding="utf-8")
    assert "_log_plugin_formats(bass_dll, handle, dll_name)" in source
    assert "BASS_PluginGetInfo" in source
