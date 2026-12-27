"""wxWidgets 3.4 gives a wx.RadioBox child buttons, and each GetChildren() call
wraps them anew, so an attribute stored on one is lost. The two walks that keep
a mark on a window (font scale, dark colours) must not depend on it."""
import gc
import sys

import pytest

from tests.conftest import destroy_now, hidden_frame

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="wxMSW radio box")


def _sizes(box):
    kids = box.GetChildren() or [box]
    return [round(k.GetFont().GetFractionalPointSize(), 2) for k in kids]


def test_font_scale_twice_at_one_percent_scales_a_radio_box_once(wx_app):
    from core import font_scale

    frame = hidden_frame()
    try:
        import wx

        box = wx.RadioBox(frame, choices=["a", "b", "c"])
        base = _sizes(box)[0]
        font_scale.apply_scale(frame, 125)
        once = _sizes(box)
        gc.collect()
        font_scale.apply_scale(frame, 125)
        assert _sizes(box) == once
        assert once[0] == pytest.approx(font_scale.scaled_point_size(base, 125), abs=0.02)
    finally:
        destroy_now(frame)


def test_dark_then_light_gives_the_radio_buttons_their_colours_back(wx_app):
    import wx
    from core import appearance

    frame = hidden_frame()
    try:
        box = wx.RadioBox(frame, choices=["a", "b"])
        before = [k.GetBackgroundColour().Get() for k in box.GetChildren()] or [box.GetBackgroundColour().Get()]
        appearance.apply_appearance(frame, True, wx.Colour, wx.NullColour)
        gc.collect()
        appearance.apply_appearance(frame, False, wx.Colour, wx.NullColour)
        after = [k.GetBackgroundColour().Get() for k in box.GetChildren()] or [box.GetBackgroundColour().Get()]
        assert after == before
    finally:
        destroy_now(frame)


def test_boxes_made_in_a_window_that_is_already_dark_stay_native(wx_app):
    """A Settings page is built after its window was painted: its controls
    inherit the white text, and one with a text colour is owner-drawn."""
    import wx
    from core import appearance
    from ui.theme_win32 import Win32

    frame = hidden_frame()
    try:
        page = wx.Panel(frame)
        appearance.apply_appearance(frame, True, wx.Colour, wx.NullColour)
        made = [wx.CheckBox(page, label="a"), wx.RadioButton(page, label="b")]
        box = wx.RadioBox(page, choices=["All", "Unread", "Groups"])
        box.SetSelection(2)
        appearance.apply_appearance(page, True, wx.Colour, wx.NullColour)
        native = Win32()
        items = native.radio_items(box.GetHandle(), 3)
        assert len(items) == 3 and box.GetSelection() == 2
        assert not any(native.is_owner_drawn(h) for h in [c.GetHandle() for c in made] + items)
    finally:
        destroy_now(frame)
