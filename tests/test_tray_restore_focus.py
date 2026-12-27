"""core/tray_restore_focus.py: the global shortcut's restore-focus setting."""
from core import tray_restore_focus as trf


def test_unknown_values_fall_back_to_the_default():
    assert trf.normalize("nonsense") == trf.LAST_FOCUSED
    assert trf.normalize(None) == trf.LAST_FOCUSED
    assert trf.normalize("chat_list") == trf.CHAT_LIST


def test_only_the_global_shortcut_reads_the_setting():
    settings = {"user_interface": {"tray_restore_focus": "chat_list"}}
    assert trf.wants_chat_list(settings, True)
    assert not trf.wants_last_focused(settings, True)
    assert not trf.wants_chat_list(settings, False)
    assert not trf.wants_last_focused(settings, False)


def test_default_is_the_last_focused_control():
    assert trf.wants_last_focused({}, True)
    assert trf.wants_last_focused(None, True)


class _Window:
    def __init__(self, parent=None):
        self.parent = parent

    def GetParent(self):
        return self.parent


class RadioBox(_Window):
    """Named like the wx class, which is how it is recognised."""


def test_a_radio_button_of_a_box_stands_for_the_box():
    """wxWidgets 3.4 reports the inner button as the focused window. Another one
    may be selected by the time the window comes back: the box knows which."""
    box = RadioBox()
    assert trf.focus_owner(_Window(box)) is box


def test_any_other_focused_window_is_remembered_as_it_is():
    plain, top = _Window(_Window()), _Window()
    assert trf.focus_owner(plain) is plain
    assert trf.focus_owner(top) is top
    assert trf.focus_owner(None) is None


def test_the_window_remembers_the_box_when_it_is_hidden(monkeypatch):
    import wx
    from main_window.window_lifecycle import WindowLifecycleMixin

    box = RadioBox()
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: _Window(box)))
    frame = type("Frame", (), {})()
    WindowLifecycleMixin._remember_focus_before_hide(frame)
    assert frame._focus_before_hide is box
