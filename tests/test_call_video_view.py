"""The call window's video keeps its proportion and stands upright, without
opening any window."""

from types import SimpleNamespace

import pytest
import wx

from core.call_video import fit_size
from main import MainWindow
from ui.call_video_view import upright


@pytest.mark.parametrize("frame,expected", [
    ((640, 360), (640, 360)),
    ((202, 360), (202, 360)),       # a phone held upright: no stretching
    ((360, 640), (202, 360)),       # the same, after being turned upright
    ((480, 360), (480, 360)),
    ((320, 180), (640, 360)),
    ((0, 360), (0, 0)),
])
def test_a_frame_fits_the_video_area_in_its_own_proportion(frame, expected):
    assert fit_size(*frame, 640, 360) == expected


@pytest.mark.parametrize("turns,expected", [
    (0, []), (1, [("90", True)]), (2, [("180",)]), (3, [("90", False)]),
])
def test_a_frame_is_turned_clockwise_by_the_phone_s_quarter_turns(turns, expected):
    done = []
    image = SimpleNamespace()
    image.Rotate90 = lambda clockwise: done.append(("90", clockwise)) or image
    image.Rotate180 = lambda: done.append(("180",)) or image

    assert upright(image, turns) is image
    assert done == expected


def test_a_shown_frame_goes_to_the_view_with_its_rotation(monkeypatch):
    shown = []
    image = SimpleNamespace(IsOk=lambda: True)
    monkeypatch.setattr(wx, "Image", lambda *a: image)
    stub = SimpleNamespace(
        _active_voice_call={"is_video": True},
        _call_remote_video_rendered=False,
        call_video_image=SimpleNamespace(set_frame=lambda *a: shown.append(a)),
    )

    MainWindow._show_call_remote_video(stub, b"jpeg", orientation=3)

    assert shown == [(image, 3)]
    assert stub._call_remote_video_rendered is True


def test_the_rotation_travels_with_the_frame_to_the_gui_thread(monkeypatch):
    queued = []
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: queued.append(kw))
    stub = SimpleNamespace(_active_voice_call={"is_video": True},
                           _show_call_remote_video=None)

    MainWindow.on_call_remote_video(stub, b"jpeg", orientation=2)

    assert queued[0]["orientation"] == 2


def test_the_call_window_forgets_the_last_frame_when_the_call_ends():
    done = []
    view = SimpleNamespace(clear=lambda: done.append("clear"),
                           Hide=lambda: done.append("hide"))
    stub = SimpleNamespace(
        _active_voice_call=None,
        voice_call_window=SimpleNamespace(Hide=lambda: None),
        call_video_image=view,
        _retry_pending_language_switch=lambda: None,
    )

    MainWindow._sync_voice_call_bar(stub)

    assert done == ["clear", "hide"]
