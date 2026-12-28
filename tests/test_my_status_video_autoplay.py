"""The "My status" window starts a video by itself, like the player for other
people's statuses: without it a low-vision user saw no picture at all."""

import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from core.transcription import temp_sweep
from status_tab.status_dialogs import TEMP_PREFIX, MyStatusDialog


def _dialog(msg_type, temp_paths=()):
    status = {"key": {"id": "s1", "fromMe": True}, "messageType": msg_type, "message": {}}
    return SimpleNamespace(
        _mw=Mock(), _statuses=[status], _current=0, _download_generation=0,
        _content_lbl=Mock(), _video_player=Mock(), _video_bitmap=Mock(),
        _play_pause_btn=Mock(), _panel=Mock(), _is_closed=False,
        _owned_temp_paths=set(temp_paths), _content_label_text=lambda: "label",
        _on_play_pause_video=Mock(), _download_and_show_image=Mock(),
    )


@pytest.mark.parametrize("msg_type, plays", [
    ("videoMessage", True), ("audioMessage", True), ("conversation", False)])
def test_video_and_audio_start_by_themselves(monkeypatch, msg_type, plays):
    later = []
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *args: later.append((fn, args)))
    dialog = _dialog(msg_type)

    MyStatusDialog._update_content(dialog)

    assert later == ([(dialog._on_play_pause_video, (None,))] if plays else [])


def test_the_copy_of_the_status_left_behind_is_removed(monkeypatch, tmp_path):
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *args: None)
    copy = tmp_path / "status.mp4"
    copy.write_bytes(b"x")
    dialog = _dialog("conversation", [str(copy)])

    MyStatusDialog._update_content(dialog)

    assert not copy.exists()
    assert dialog._owned_temp_paths == set()


class _Player:
    is_playing = False


def test_asking_twice_before_it_arrives_downloads_once(monkeypatch):
    started = []
    monkeypatch.setattr(threading, "Thread", lambda **kw: SimpleNamespace(
        start=lambda: started.append(kw)))
    dialog = _dialog("videoMessage")
    dialog._video_player = _Player()
    dialog._video_local_path = None
    dialog._video_download_status_id = None
    dialog._video_pending_id = None
    dialog._download_and_play_video = Mock()

    MyStatusDialog._on_play_pause_video(dialog, None)
    MyStatusDialog._on_play_pause_video(dialog, None)

    assert len(started) == 1


@pytest.mark.parametrize("asked_at, shown", [(3, True), (2, False)])
def test_only_the_status_still_shown_reports_a_failed_download(monkeypatch, asked_at, shown):
    box = Mock()
    monkeypatch.setattr(wx, "MessageBox", box)
    dialog = _dialog("videoMessage")
    dialog._download_generation = 3

    MyStatusDialog._show_download_error(dialog, "expired", asked_at)

    assert box.called is shown


def test_the_temporary_video_has_a_name_the_startup_sweep_removes():
    assert TEMP_PREFIX in temp_sweep.PREFIXES
