"""The decrypted copy a video message is played from does not stay in %TEMP%."""
import os
import tempfile
from types import SimpleNamespace

from core import video_player
from core.transcription import temp_sweep
from ui.conversation_panel import media_files


def test_a_copy_that_can_be_deleted_is_deleted(tmp_path):
    path = tmp_path / "a.mp4"
    path.write_bytes(b"x")
    assert video_player.remove_owned_files([str(path)]) == []
    assert not path.exists()


def test_a_file_that_is_already_gone_is_done(tmp_path):
    assert video_player.remove_owned_files([str(tmp_path / "missing.mp4")]) == []


def test_a_file_that_is_still_open_is_kept_for_the_next_stop(tmp_path, monkeypatch):
    path = tmp_path / "a.mp4"
    path.write_bytes(b"x")
    real = os.unlink

    def refuse(target):
        raise PermissionError(13, "in use")
    monkeypatch.setattr(os, "unlink", refuse)
    assert video_player.remove_owned_files([str(path)]) == [str(path)]
    monkeypatch.setattr(os, "unlink", real)
    assert video_player.remove_owned_files([str(path)]) == []
    assert not path.exists()


def test_the_prefix_is_swept_after_a_crash():
    assert media_files.VIDEO_TEMP_PREFIX in temp_sweep.PREFIXES


def _stopped_player(owned):
    import threading
    return SimpleNamespace(
        _stop_event=threading.Event(), _eof_reached=True, _timer=SimpleNamespace(Stop=lambda: None),
        _tempo_ctrl=None, _audio_stream=None, _kill_ffmpeg_without_waiting=lambda: None, _drain_frames=lambda: None,
        _discard_temp_wav=lambda: None,
        _is_active=True, is_playing=True, is_paused=True, _owned_paths=list(owned))


def test_stop_removes_what_the_player_owns(tmp_path):
    owned = tmp_path / "owned.mp4"
    other = tmp_path / "other.mp4"
    owned.write_bytes(b"x")
    other.write_bytes(b"x")
    player = _stopped_player([str(owned)])
    video_player.VideoPlayer.stop(player)
    assert not owned.exists() and other.exists() and player._owned_paths == []


def test_loading_the_next_video_removes_the_previous_copy_but_not_the_new_one(tmp_path):
    first, second = tmp_path / "1.mp4", tmp_path / "2.mp4"
    first.write_bytes(b"x")
    second.write_bytes(b"x")
    player = _stopped_player([str(first)])
    player.stop = lambda: video_player.VideoPlayer.stop(player)
    player._start_audio = lambda *a: None
    player._start_video_pipe = lambda: None
    player._generation = 0
    video_player.VideoPlayer.load_and_play(player, str(second), 1.0, owned=True)
    assert not first.exists() and second.exists()
    assert player._owned_paths == [str(second)]


def test_a_video_played_to_the_end_removes_its_copy_at_once(tmp_path):
    """Not at the next stop: the plaintext must not wait in %TEMP% after the end."""
    copy = tmp_path / "played.mp4"
    copy.write_bytes(b"x")
    player = _stopped_player([str(copy)])
    player.stop = lambda: video_player.VideoPlayer.stop(player)
    video_player.VideoPlayer._on_playback_finished(player)
    assert not copy.exists() and player._owned_paths == [] and not player.is_playing
