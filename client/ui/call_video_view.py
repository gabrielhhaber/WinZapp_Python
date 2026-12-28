"""The other side's video in the call window.

A panel that paints each frame itself, double buffered: a ``wx.StaticBitmap``
erased its background at every frame, ten to fifteen times a second, which
shows as flicker. The frame keeps its proportion (black bars fill the rest) and
is turned upright when the phone says it was held sideways. It never takes the
keyboard focus.
"""

import wx

from core.call_video import fit_size

VIDEO_SIZE = (640, 360)


def upright(image, quarter_turns: int):
    """``image`` turned ``quarter_turns`` clockwise."""
    turns = quarter_turns % 4
    if turns == 1:
        return image.Rotate90(True)
    if turns == 2:
        return image.Rotate180()
    if turns == 3:
        return image.Rotate90(False)
    return image


class CallVideoView(wx.Panel):
    def __init__(self, parent):
        super().__init__(parent, size=VIDEO_SIZE)
        self.SetMinSize(VIDEO_SIZE)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self._image = None
        self._bitmap = None
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_SIZE, self._on_size)

    def AcceptsFocus(self):
        return False

    def AcceptsFocusFromKeyboard(self):
        return False

    def set_frame(self, image, quarter_turns: int = 0) -> None:
        self._image = upright(image, quarter_turns)
        self._bitmap = None
        self.Refresh(eraseBackground=False)

    def clear(self) -> None:
        self._image = self._bitmap = None
        self.Refresh(eraseBackground=False)

    def _on_size(self, event):
        self._bitmap = None
        self.Refresh(eraseBackground=False)
        event.Skip()

    def _on_paint(self, _event):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.BLACK_BRUSH)
        dc.Clear()
        if self._image is None:
            return
        box_width, box_height = self.GetClientSize()
        width, height = fit_size(
            self._image.GetWidth(), self._image.GetHeight(), box_width, box_height)
        if not width:
            return
        if self._bitmap is None:
            self._bitmap = wx.Bitmap(
                self._image.Scale(width, height, wx.IMAGE_QUALITY_HIGH))
        dc.DrawBitmap(self._bitmap, (box_width - width) // 2, (box_height - height) // 2)
