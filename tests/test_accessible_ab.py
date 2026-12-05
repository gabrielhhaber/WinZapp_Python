"""core/accessible_ab.py: the environment switch for running without accessibles."""

from types import SimpleNamespace

from core import accessible_ab


def _wx():
    class Window:
        def SetAccessible(self, accessible):
            self.attached = accessible
    return SimpleNamespace(Window=Window)


def test_off_by_default_and_for_other_values():
    for environ in ({}, {accessible_ab.ENVIRONMENT_VARIABLE: ""},
                    {accessible_ab.ENVIRONMENT_VARIABLE: "0"}):
        wx = _wx()
        assert accessible_ab.apply(wx, environ) is False
        window = wx.Window()
        window.SetAccessible("object")
        assert window.attached == "object"


def test_on_makes_set_accessible_a_no_op():
    wx = _wx()
    assert accessible_ab.apply(wx, {accessible_ab.ENVIRONMENT_VARIABLE: " 1 "}) is True
    window = wx.Window()
    window.SetAccessible("object")
    assert not hasattr(window, "attached")
