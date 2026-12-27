"""ui/system_accessible.py: Windows, not wx, answers screen readers for buttons,
check boxes and radio buttons."""
import ctypes
import sys
import sysconfig
from types import SimpleNamespace

import pytest

from tests.conftest import destroy_now, hidden_frame
from ui import system_accessible as sa

native = pytest.mark.skipif(
    sys.platform != "win32" or sysconfig.get_platform() != "win-amd64",
    reason="the machine code is for 64-bit x86 Windows")


# ── The code itself, called without any window ───────────────────────────────

@pytest.fixture
def procedure():
    """(call, passed on): the code with a recorder in place of DefSubclassProc."""
    LRESULT = ctypes.c_ssize_t
    passed = []
    signature = (LRESULT, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, LRESULT)

    @ctypes.WINFUNCTYPE(*signature)
    def following(hwnd, message, wparam, lparam):
        passed.append((hwnd, message, wparam, lparam))
        return 0x1122334455667788

    address = sa._load_code(sa._machine_code(ctypes.cast(following, ctypes.c_void_p).value))
    call = ctypes.WINFUNCTYPE(*signature, ctypes.c_size_t, ctypes.c_size_t)(address)
    yield (lambda *message: call(*message, 7, 9)), passed
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint]
    assert kernel32.VirtualFree(address, 0, 0x8000)


@native
@pytest.mark.parametrize("lparam", [-4, 0xFFFFFFFC])
def test_the_question_for_the_control_is_answered_with_no_object(procedure, lparam):
    """The object id is 32 bits wide, sign-extended or not."""
    call, passed = procedure
    assert call(0x1234, sa.WM_GETOBJECT, 0xFFFFFFFF, lparam) == 0
    assert passed == []


@native
@pytest.mark.parametrize("message", [
    (0x1234, sa.WM_GETOBJECT, 0, 0),                # OBJID_WINDOW
    (0x1234, sa.WM_GETOBJECT, 0, -25),              # UiaRootObjectId
    (0x1234, sa.WM_GETOBJECT, 0, -12),              # OBJID_QUERYCLASSNAMEIDX
    (0x1234, 0x0007, 5, -4),                        # WM_SETFOCUS
    (0x7FFF00001234, 0x000D, 0x7FFF12345678, 0x7FFF87654321),   # 64-bit arguments
])
def test_every_other_message_goes_on_untouched(procedure, message):
    call, passed = procedure
    assert call(*message) == 0x1122334455667788
    assert passed == [message]


@native
def test_the_frame_of_a_radio_box_is_not_a_fixed_text():
    LRESULT = ctypes.c_ssize_t
    passed = []
    signature = (LRESULT, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, LRESULT)

    @ctypes.WINFUNCTYPE(*signature)
    def following(hwnd, message, wparam, lparam):
        passed.append((hwnd, message, wparam, lparam))
        return 0x100

    address = sa._load_code(sa._frame_machine_code(ctypes.cast(following, ctypes.c_void_p).value))
    call = ctypes.WINFUNCTYPE(*signature, ctypes.c_size_t, ctypes.c_size_t)(address)
    assert call(1, sa.WM_GETDLGCODE, 0, 0, 7, 9) == 0 and passed == []
    for message in ((1, 0x86, 2, 3), (1, 0x187, 2, 3), (0x7FFF00001234, sa.WM_GETOBJECT, 0, -4)):
        assert call(*message, 7, 9) == 0x100
        assert passed.pop() == message


@native
def test_the_frame_of_a_radio_box_is_prepared_once_and_hands_the_focus_on(frame, monkeypatch):
    import wx
    box = wx.RadioBox(frame, label="&Kind", choices=["A", "B"])
    ask = ctypes.windll.user32.SendMessageW
    static = 0x100
    assert ask(ctypes.c_void_p(box.GetHandle()), sa.WM_GETDLGCODE, 0, 0) & static
    sa.update_window(frame)
    sa.update_window(frame)
    assert ask(ctypes.c_void_p(box.GetHandle()), sa.WM_GETDLGCODE, 0, 0) == 0


@pytest.mark.parametrize("focused,moves", [(77, 1), (78, 0)])
def test_only_the_frame_itself_gives_the_focus_away(monkeypatch, focused, moves):
    """wx sends the event for the options too, while an arrow key moves them."""
    given = []
    user32 = SimpleNamespace(GetFocus=lambda: focused)
    user32.GetFocus.restype = None
    monkeypatch.setattr(sa.ctypes, "windll", SimpleNamespace(user32=user32), raising=False)

    class Box:
        GetHandle = staticmethod(lambda: 77)
        SetFocus = staticmethod(lambda: given.append(1))
    sa._on_frame_focus(SimpleNamespace(Skip=lambda: None, GetEventObject=lambda: Box))
    assert len(given) == moves


# ── Who should answer ────────────────────────────────────────────────────────

class _FromWx:
    """What wx itself made, as wxPython shows it."""


_FromWx.__module__ = "wx._core"


class _Ours:
    """An accessibility class of WinZapp's."""


def _control(accessible):
    return SimpleNamespace(GetAccessible=lambda: accessible, GetHandle=lambda: 0)


@pytest.mark.parametrize("accessible,windows", [(None, True), (_FromWx(), True), (_Ours(), False)])
def test_only_a_class_of_winzapps_own_keeps_answering(accessible, windows):
    assert sa.windows_should_answer(_control(accessible)) is windows


@pytest.mark.parametrize("version,expected", [
    ((4, 2, 4, "", ""), False), ((4, 3, 2, "", ""), True), ((4, 4, 0, "", ""), True),
    ((5, 0, 0, "", ""), True)])
def test_only_a_wx_that_makes_objects_needs_it(monkeypatch, version, expected):
    monkeypatch.setattr(sa.wx, "VERSION", version)
    monkeypatch.setattr(sa.sys, "platform", "win32")
    assert sa.needed() is expected
    monkeypatch.setattr(sa.sys, "platform", "darwin")
    assert sa.needed() is False


def test_nothing_is_installed_where_it_cannot_run(monkeypatch):
    app = SimpleNamespace(Bind=lambda *args: pytest.fail("bound"))
    monkeypatch.setattr(sa, "needed", lambda: True)
    monkeypatch.setattr(sa, "_hooks", False)
    assert sa.install(app) is False
    monkeypatch.setattr(sa, "needed", lambda: False)
    monkeypatch.setattr(sa, "_hooks", None)
    assert sa.install(app) is False and sa._hooks is None
    assert sa.install(None) is False


def test_another_processor_leaves_wx_in_charge(monkeypatch):
    monkeypatch.setattr(sa, "_hooks", None)
    monkeypatch.setattr(sysconfig, "get_platform", lambda: "win-arm64")
    monkeypatch.setattr(sa, "_build_hooks", lambda: pytest.fail("built"))
    assert not sa._get_hooks()


def test_memory_that_is_refused_leaves_wx_in_charge(monkeypatch):
    def refuse():
        raise OSError("no executable memory")
    monkeypatch.setattr(sa, "_hooks", None)
    monkeypatch.setattr(sysconfig, "get_platform", lambda: "win-amd64")
    monkeypatch.setattr(sa, "_build_hooks", refuse)
    assert not sa._get_hooks()


# ── On real controls, in a frame the desktop never sees ──────────────────────

def _ask(hwnd):
    """(name, role, state) a screen reader gets for the control."""
    from comtypes import COMError
    from comtypes.automation import VARIANT
    from tests.test_shortcut_annotation import _accessibility_object

    accessible = _accessibility_object(hwnd)

    def read(method):
        try:
            return getattr(accessible, method)(VARIANT(0))
        except COMError:
            return None
    return read("get_accName"), read("get_accRole"), read("get_accState")


@pytest.fixture
def frame(wx_app):
    frame = hidden_frame()
    yield frame
    destroy_now(frame)


def _asked_accessible(control):
    """An accessible object that counts the questions it gets, installed as
    wx's own would be: `windows_should_answer` takes it for wx's."""
    import wx

    class Counting(wx.Accessible):
        asked = 0

        def GetName(self, child):
            Counting.asked += 1
            return (wx.ACC_OK, "from wx")

    Counting.__module__ = "wx._core"
    accessible = Counting(control)
    control.SetAccessible(accessible)
    return accessible


@native
def test_windows_answers_and_the_object_of_wx_is_never_asked(frame):
    import wx
    for kind in (wx.Button, wx.ToggleButton, wx.CheckBox, wx.RadioButton):
        control = kind(frame, label="Emoji")
        accessible = _asked_accessible(control)
        assert _ask(control.GetHandle())[0] == "from wx"    # the control of the test itself
        before = type(accessible).asked
        sa.update_window(frame)
        sa.update_window(frame)     # again: still once, still harmless
        name, role, state = _ask(control.GetHandle())
        assert name == "Emoji" and type(accessible).asked == before, kind
        plain = kind(frame, label="Emoji")
        assert (role, state) == _ask(plain.GetHandle())[1:], kind


@native
def test_a_checked_box_is_reported_checked(frame):
    import wx
    box = wx.CheckBox(frame, label="Box")
    sa.update_window(frame)
    unchecked = _ask(box.GetHandle())[2]
    box.SetValue(True)
    assert unchecked & 0x10 == 0 and _ask(box.GetHandle())[2] & 0x10    # STATE_SYSTEM_CHECKED


@native
def test_the_items_of_a_radio_box_keep_their_role_and_state(frame):
    import wx
    from ui.theme_win32 import Win32
    box = wx.RadioBox(frame, choices=["All", "Unread"])
    box.SetSelection(1)
    sa.update_window(frame)
    items = Win32().radio_items(box.GetHandle(), 2)
    answers = [_ask(hwnd) for hwnd in items]
    assert [name for name, _role, _state in answers] == ["All", "Unread"]
    assert [role for _name, role, _state in answers] == [0x2D, 0x2D]    # ROLE_SYSTEM_RADIOBUTTON
    assert [bool(state & 0x10) for _name, _role, state in answers] == [False, True]
    assert all(child.GetAccessible() is None for child in box.GetChildren())


@native
def test_a_class_of_winzapps_own_takes_the_control_back(frame):
    """Given after the window was prepared, as by the "sending" notice."""
    import wx
    button = wx.Button(frame, label="Send")
    sa.update_window(frame)
    accessible = _asked_accessible(button)
    type(accessible).__module__ = "ui.accessible"
    sa.update_control(button)
    assert _ask(button.GetHandle())[0] == "from wx"
    button.SetAccessible(None)
    sa.update_control(button)
    assert _ask(button.GetHandle())[0] == "Send"


@native
def test_an_owner_drawn_box_is_left_to_wx(frame):
    import wx
    box = wx.CheckBox(frame, label="Box")
    box.SetForegroundColour(wx.Colour("#FFFFFF"))
    assert sa._is_owner_drawn(box)
    assert not sa.windows_should_answer(box)


def test_other_controls_are_not_touched(frame, monkeypatch):
    import wx
    monkeypatch.setattr(sa, "_get_hooks", lambda: pytest.fail("touched"))
    wx.TextCtrl(frame), wx.ListCtrl(frame), wx.CheckListBox(frame, choices=["a"]), wx.Choice(frame)
    sa.update_window(frame)


@native
def test_controls_that_come_and_go_leave_one_page_of_code(frame, monkeypatch):
    import wx
    built = []
    load = sa._load_code
    monkeypatch.setattr(sa, "_hooks", None)
    monkeypatch.setattr(sa, "_load_code", lambda code: built.append(1) or load(code))
    for number in range(200):
        button = wx.Button(frame, label=str(number))
        sa.update_control(button)
        assert _ask(button.GetHandle())[0] == str(number)
        button.Destroy()
    assert len(built) == 1


def test_a_control_newer_than_its_window_is_prepared_when_it_takes_the_focus(wx_app, frame, monkeypatch):
    """Through wx's own event: it must reach the application from inside a
    panel, and from a dialog, which stops most events."""
    import wx
    seen = []
    monkeypatch.setattr(sa, "update_control", seen.append)
    monkeypatch.setattr(sa, "needed", lambda: True)
    monkeypatch.setattr(sa, "_get_hooks", lambda: True)
    assert sa.install(wx_app)
    try:
        panel = wx.Panel(frame)
        button = wx.Button(panel, label="late")
        button.GetEventHandler().ProcessEvent(wx.ChildFocusEvent(button))
        assert button in seen
        seen.clear()
        panel.SetExtraStyle(wx.WS_EX_BLOCK_EVENTS)
        button.GetEventHandler().ProcessEvent(wx.ChildFocusEvent(button))
        assert button in seen
    finally:
        wx_app.Unbind(wx.EVT_SHOW, handler=sa._on_show)
        wx_app.Unbind(wx.EVT_CHILD_FOCUS, handler=sa._on_child_focus)


@pytest.mark.parametrize("shown,top_level,expected", [
    (True, True, 1), (False, True, 0), (True, False, 0)])
def test_a_window_is_prepared_when_it_is_shown(monkeypatch, shown, top_level, expected):
    seen, skipped = [], []
    monkeypatch.setattr(sa, "update_window", seen.append)
    window = SimpleNamespace(IsTopLevel=lambda: top_level)
    sa._on_show(SimpleNamespace(
        Skip=lambda: skipped.append(1), IsShown=lambda: shown, GetEventObject=lambda: window))
    assert len(seen) == expected and skipped == [1]


def test_a_window_destroyed_meanwhile_is_passed_over():
    def gone():
        raise RuntimeError("deleted")
    visited = []
    kept = SimpleNamespace(GetChildren=lambda: visited.append(1) or [])
    dead = SimpleNamespace(GetChildren=gone)
    sa.update_window(SimpleNamespace(GetChildren=lambda: [kept, dead, kept]))
    assert visited == [1, 1]


def test_a_window_that_comes_back_is_not_walked_again(monkeypatch):
    """The main window, each time it leaves the tray."""
    seen = []
    monkeypatch.setattr(sa, "update_window", seen.append)
    window = SimpleNamespace(IsTopLevel=lambda: True)
    for _ in range(3):
        sa._on_show(SimpleNamespace(
            Skip=lambda: None, IsShown=lambda: True, GetEventObject=lambda: window))
    assert seen == [window]


def test_new_controls_that_cannot_be_prepared_do_not_stop_their_page(monkeypatch):
    def fail(window):
        raise OSError("refused")
    monkeypatch.setattr(sa, "needed", lambda: True)
    monkeypatch.setattr(sa, "update_window", fail)
    sa.update_new_controls(object())


def test_the_program_installs_it_before_any_window():
    """main.py's startup cannot run in a test, so its order is read from the
    parsed code: after wx.App() and before the main window is made."""
    import ast
    import pathlib
    source = pathlib.Path(sa.__file__).resolve().parents[1] / "main.py"
    calls = {ast.unparse(node.func): node.lineno
             for node in ast.walk(ast.parse(source.read_text(encoding="utf-8")))
             if isinstance(node, ast.Call)}
    assert calls["wx.App"] < calls["system_accessible.install"] < calls["MainWindow"]
