"""The picture of the account's own video/photo statuses, in the My status dialog.

The dialog was fitted to its content while the picture control was hidden, so
the picture shown later was cut off or pushed out of sight. The dialog now
grows to hold it, and a photo status is drawn too. No window is opened: the
methods run on a plain stub.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import wx

from status_tab import status_dialogs
from status_tab.status_dialogs import MyStatusDialog, grown_size


def test_grown_size_never_shrinks_and_reaches_the_best_size():
    assert grown_size((300, 200), (340, 480)) == (340, 480)
    assert grown_size((700, 600), (340, 480)) == (700, 600)
    assert grown_size((300, 700), (340, 480)) == (340, 700)


class _Dialog:
    _refit_dialog = MyStatusDialog._refit_dialog
    _on_video_frame_size_known = MyStatusDialog._on_video_frame_size_known

    def __init__(self, current=(300, 200), best=(340, 480)):
        self._video_bitmap = Mock()
        self.Layout = Mock()
        self.SetSize = Mock()
        self.GetSize = Mock(return_value=current)
        sizer = Mock()
        self._panel = SimpleNamespace(GetSizer=lambda: sizer)
        self._outer = Mock()
        self._outer.ComputeFittingWindowSize = Mock(return_value=best)


def test_refit_grows_the_dialog_to_hold_the_picture():
    dialog = _Dialog()
    dialog._refit_dialog()
    dialog.SetSize.assert_called_once_with((340, 480))
    dialog.Layout.assert_called()


def test_refit_before_the_dialog_is_built_only_lays_out():
    dialog = _Dialog()
    del dialog._outer
    dialog._refit_dialog()
    dialog.SetSize.assert_not_called()
    dialog.Layout.assert_called_once()


def test_a_frame_size_shrink_wraps_the_box_and_refits():
    dialog = _Dialog()
    dialog._on_video_frame_size_known(480, 270)
    dialog._video_bitmap.SetMinSize.assert_called_once_with((480, 270))
    dialog.SetSize.assert_called_once()


class _PhotoDialog(_Dialog):
    _show_downloaded_image = MyStatusDialog._show_downloaded_image

    def __init__(self, status_id="S1", generation=3):
        super().__init__()
        self._is_closed = False
        self._download_generation = generation
        self._statuses = [{"key": {"id": status_id}}]
        self._current = 0

    def __bool__(self):
        return True


def _fake_wx(monkeypatch, ok=True, size=(800, 400)):
    image = Mock()
    image.IsOk.return_value = ok
    image.GetWidth.return_value, image.GetHeight.return_value = size
    scaled = Mock()
    scaled.GetWidth.return_value, scaled.GetHeight.return_value = 320, 160
    image.Scale.return_value = scaled
    monkeypatch.setattr(wx, "MemoryInputStream", lambda *a: object())
    monkeypatch.setattr(wx, "Image", lambda *a: image)
    monkeypatch.setattr(wx, "Bitmap", lambda img: img)
    return image, scaled


def test_a_photo_is_scaled_into_the_box_and_shown(monkeypatch):
    image, scaled = _fake_wx(monkeypatch)
    dialog = _PhotoDialog()
    dialog._show_downloaded_image(b"jpeg", "S1", 3)
    image.Scale.assert_called_once()
    dialog._video_bitmap.SetBitmap.assert_called_once_with(scaled)
    dialog._video_bitmap.Show.assert_called_once()
    dialog.SetSize.assert_called_once()


def test_a_photo_for_a_status_already_left_is_dropped(monkeypatch):
    _fake_wx(monkeypatch)
    dialog = _PhotoDialog()
    dialog._show_downloaded_image(b"jpeg", "OTHER", 3)
    dialog._show_downloaded_image(b"jpeg", "S1", 2)
    dialog._video_bitmap.SetBitmap.assert_not_called()


def test_an_unreadable_photo_shows_nothing(monkeypatch):
    _fake_wx(monkeypatch, ok=False)
    dialog = _PhotoDialog()
    dialog._show_downloaded_image(b"bad", "S1", 3)
    dialog._video_bitmap.SetBitmap.assert_not_called()
