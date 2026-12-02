"""core/menu_binds.py: a pop-up menu leaves no EVT_MENU handler on its window."""

import wx

from core.menu_binds import releases_menu_binds


class _Window:
    """What the decorator needs of a wx window: Bind() and Unbind()."""

    def __init__(self):
        self.handlers = []

    def Bind(self, event, handler, source=None, id=wx.ID_ANY, id2=wx.ID_ANY):
        self.handlers.append((event, handler, source, id, id2))

    def Unbind(self, event, source=None, id=wx.ID_ANY, id2=wx.ID_ANY, handler=None):
        self.handlers.remove((event, handler, source, id, id2))

    @releases_menu_binds
    def popup(self, items=("a", "b")):
        for item in items:
            self.Bind(wx.EVT_MENU, lambda e: None, item)
        self.Bind(wx.EVT_BUTTON, self.popup)  # not a menu handler
        assert len([h for h in self.handlers if h[0] is wx.EVT_MENU]) >= len(items)
        return "shown"

    @releases_menu_binds
    def outer(self):
        self.Bind(wx.EVT_MENU, lambda e: None, "outer-item")
        self.popup(("inner",))
        return len([h for h in self.handlers if h[0] is wx.EVT_MENU])


def test_menu_handlers_are_gone_after_the_popup():
    window = _Window()
    assert window.popup() == "shown"
    assert [h[0] for h in window.handlers if h[0] is wx.EVT_MENU] == []


def test_opening_the_menu_again_does_not_accumulate():
    window = _Window()
    for _ in range(50):
        window.popup()
    assert [h for h in window.handlers if h[0] is wx.EVT_MENU] == []


def test_other_events_are_left_alone():
    window = _Window()
    window.popup()
    assert [h[0] for h in window.handlers] == [wx.EVT_BUTTON]


def test_bind_is_the_windows_own_again_afterwards():
    window = _Window()
    window.popup()
    assert "Bind" not in vars(window)


def test_the_handlers_go_even_when_the_method_raises():
    window = _Window()

    @releases_menu_binds
    def boom(self):
        self.Bind(wx.EVT_MENU, lambda e: None, "item")
        raise RuntimeError("x")

    try:
        boom(window)
    except RuntimeError:
        pass
    assert [h for h in window.handlers if h[0] is wx.EVT_MENU] == []
    assert "Bind" not in vars(window)


def test_a_nested_release_leaves_unbinding_to_the_outer_method():
    window = _Window()
    assert window.outer() == 2
    assert [h for h in window.handlers if h[0] is wx.EVT_MENU] == []
