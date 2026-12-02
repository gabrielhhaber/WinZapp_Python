"""core/ui_census.py: counting windows and formatting the census line."""

from core import ui_census


class _Win:
    def __init__(self, *children):
        self._children = list(children)

    def GetChildren(self):
        return self._children


def test_count_windows_counts_every_descendant_once():
    shared = _Win()
    top_a = _Win(_Win(shared), _Win())
    top_b = _Win(shared)
    assert ui_census.count_windows([top_a, top_b]) == (2, 5)


def test_count_windows_survives_a_window_that_cannot_list_children():
    class _Broken:
        def GetChildren(self):
            raise RuntimeError("deleted")
    assert ui_census.count_windows([_Broken()]) == (1, 1)


def test_census_line_has_only_counts():
    line = ui_census.census_line(3, 120, 450, 210, 40)
    assert line == "[ui-census] top_levels=3 windows=120 gdi=450 user=210 py_threads=40"


def test_census_line_marks_missing_handle_counts():
    assert "gdi=n/a user=n/a" in ui_census.census_line(1, 2, None, None, 3)


def test_handle_counts_use_private_dll_objects(monkeypatch):
    """The shared ctypes.windll objects are used by other code with default
    argument types, so the census must not give them argtypes or restypes."""
    import sys
    import types

    shared = types.SimpleNamespace(kernel32=types.SimpleNamespace(), user32=types.SimpleNamespace())
    fake_ctypes = types.ModuleType("ctypes")
    fake_ctypes.windll = shared
    fake_ctypes.WinDLL = lambda name: types.SimpleNamespace(
        GetCurrentProcess=types.SimpleNamespace(),
        GetGuiResources=types.SimpleNamespace())
    fake_wintypes = types.ModuleType("ctypes.wintypes")
    fake_wintypes.HANDLE = fake_wintypes.DWORD = object
    fake_ctypes.wintypes = fake_wintypes
    monkeypatch.setitem(sys.modules, "ctypes", fake_ctypes)
    monkeypatch.setitem(sys.modules, "ctypes.wintypes", fake_wintypes)
    monkeypatch.setattr(ui_census.sys, "platform", "win32")
    ui_census.gui_handles()  # the private objects have no callable: it falls back
    assert vars(shared.kernel32) == {} and vars(shared.user32) == {}
