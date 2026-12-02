"""core/menu_binds.py: a pop-up menu leaves no EVT_MENU handler on its window."""

import wx

from core.menu_binds import releases_menu_binds


class _Menu:
    """The menu of a pop-up: its items cannot be asked once it is destroyed."""

    def __init__(self):
        self.alive = True
        self._next_id = 100

    def item(self):
        self._next_id += 1
        return _Item(self, self._next_id)

    def Destroy(self):
        self.alive = False


class _Item:
    def __init__(self, menu, item_id):
        self._menu = menu
        self._id = item_id

    def GetId(self):
        if not self._menu.alive:
            raise RuntimeError("wrapped C/C++ object has been deleted")
        return self._id


class _Window:
    """What the decorator needs of a wx window: Bind() and Unbind()."""

    def __init__(self):
        self.handlers = []

    def Bind(self, event, handler, source=None, id=wx.ID_ANY, id2=wx.ID_ANY):
        # Like wx: a source is turned into its id when the handler is bound.
        if source is not None:
            id = source.GetId()
        self.handlers.append((event, handler, id, id2))

    def Unbind(self, event, source=None, id=wx.ID_ANY, id2=wx.ID_ANY, handler=None):
        if source is not None:
            id = source.GetId()  # raises for an item of a destroyed menu
        self.handlers.remove((event, handler, id, id2))

    def menu_handlers(self):
        return [h for h in self.handlers if h[0] is wx.EVT_MENU]

    @releases_menu_binds
    def popup(self, count=2):
        menu = _Menu()
        for _ in range(count):
            self.Bind(wx.EVT_MENU, lambda e: None, menu.item())
        self.Bind(wx.EVT_BUTTON, self.popup)  # not a menu handler
        assert len(self.menu_handlers()) >= count
        menu.Destroy()  # as every pop-up method does before it returns
        return "shown"

    @releases_menu_binds
    def outer(self):
        menu = _Menu()
        self.Bind(wx.EVT_MENU, lambda e: None, menu.item())
        self.popup(1)
        menu.Destroy()
        return len(self.menu_handlers())


def test_menu_handlers_are_gone_after_the_popup_even_though_its_menu_is_destroyed():
    window = _Window()
    assert window.popup() == "shown"
    assert window.menu_handlers() == []


def test_opening_the_menu_again_does_not_accumulate():
    window = _Window()
    for _ in range(50):
        window.popup()
    assert window.menu_handlers() == []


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
        menu = _Menu()
        self.Bind(wx.EVT_MENU, lambda e: None, menu.item())
        menu.Destroy()
        raise RuntimeError("x")

    try:
        boom(window)
    except RuntimeError:
        pass
    assert window.menu_handlers() == []
    assert "Bind" not in vars(window)


def test_a_nested_release_leaves_unbinding_to_the_outer_method():
    window = _Window()
    assert window.outer() == 2
    assert window.menu_handlers() == []


def test_an_object_without_bind_just_runs_the_method():
    class _Stub:
        @releases_menu_binds
        def popup(self):
            return "ran"

    assert _Stub().popup() == "ran"


def test_bind_arguments_are_forwarded_as_given():
    calls = []

    class _Narrow:
        def Bind(self, event, handler, source=None):
            calls.append((event, source))

        def Unbind(self, event, source=None, id=wx.ID_ANY, id2=wx.ID_ANY, handler=None):
            pass

        @releases_menu_binds
        def popup(self):
            self.Bind(wx.EVT_MENU, lambda e: None, _Menu().item())

    _Narrow().popup()
    assert len(calls) == 1
