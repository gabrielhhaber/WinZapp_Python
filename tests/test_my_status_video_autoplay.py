"""The "My status" window starts a video by itself, like the player for other
people's statuses: without it a low-vision user saw no picture at all."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from status_tab.status_dialogs import MyStatusDialog


def _dialog(msg_type, temp_paths=()):
    status = {"key": {"id": "s1", "fromMe": True}, "messageType": msg_type, "message": {}}
    return SimpleNamespace(
        _mw=Mock(), _statuses=[status], _current=0, _download_generation=0,
        _content_lbl=Mock(), _video_player=Mock(), _video_bitmap=Mock(),
        _play_pause_btn=Mock(), _refit_dialog=Mock(), _is_closed=False,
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
