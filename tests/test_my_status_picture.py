"""The picture of the account's own video/photo statuses, in the My status dialog.

It is drawn on the same surface as the player for other people's statuses, which
takes the rest of the maximized window and enlarges a small picture to fill it
(a low-vision user saw their own video in a small box). No window is opened:
the methods run on a plain stub.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import wx

from status_tab.status_dialogs import MyStatusDialog


class _PhotoDialog:
    _show_downloaded_image = MyStatusDialog._show_downloaded_image

    def __init__(self, status_id="S1", generation=3):
        self._video_bitmap = Mock()
        self._panel = SimpleNamespace(Layout=Mock())
        self._is_closed = False
        self._download_generation = generation
        self._statuses = [{"key": {"id": status_id}}]
        self._current = 0

    def __bool__(self):
        return True


def _fake_image(monkeypatch, ok=True):
    image = Mock()
    image.IsOk.return_value = ok
    monkeypatch.setattr(wx, "Image", lambda *a: image)
    return image


def test_a_photo_is_shown_on_the_surface_that_fills_the_window(monkeypatch):
    image = _fake_image(monkeypatch)
    dialog = _PhotoDialog()
    dialog._show_downloaded_image(b"jpeg", "S1", 3)
    dialog._video_bitmap.SetImage.assert_called_once_with(image)
    dialog._video_bitmap.Show.assert_called_once()
    dialog._panel.Layout.assert_called_once()


def test_a_photo_for_a_status_already_left_is_dropped(monkeypatch):
    _fake_image(monkeypatch)
    dialog = _PhotoDialog()
    dialog._show_downloaded_image(b"jpeg", "OTHER", 3)
    dialog._show_downloaded_image(b"jpeg", "S1", 2)
    dialog._video_bitmap.SetImage.assert_not_called()


def test_an_unreadable_photo_shows_nothing(monkeypatch):
    _fake_image(monkeypatch, ok=False)
    dialog = _PhotoDialog()
    dialog._show_downloaded_image(b"bad", "S1", 3)
    dialog._video_bitmap.SetImage.assert_not_called()
