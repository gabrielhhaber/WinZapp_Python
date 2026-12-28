"""ui/radio_box_letters.py: Alt+letter in the caption of a group of options.

Reported in Settings, Notifications: Alt+D did nothing and NVDA never read it.
Focus is only recorded here, never moved; the real keys, through Windows, are in
tests/test_radio_box_keys_gui.py (CI only).
"""
import ast
import ctypes
import pathlib
import sys
import sysconfig
from types import SimpleNamespace

import pytest
import wx

from tests.conftest import destroy_now, hidden_frame
from ui import radio_box_letters as rbl
from ui import system_accessible

windows = pytest.mark.skipif(sys.platform != "win32", reason="Alt letters are Windows' own")
native = pytest.mark.skipif(
    sys.platform != "win32" or sysconfig.get_platform() != "win-amd64",
    reason="the machine code is for 64-bit x86 Windows")
CHOICES = ["All", "Some", "None"]


@pytest.fixture
def frame(wx_app):
    frame = hidden_frame()
    frame.focused = []
    yield frame
    destroy_now(frame)


class _Box(wx.RadioBox):
    def SetFocus(self):
        wx.GetTopLevelParent(self).focused.append(self)


def _box(parent, label):
    return _Box(parent, label=label, choices=CHOICES)


@pytest.fixture
def installed(wx_app):
    assert rbl.install(wx_app)
    yield
    wx_app.Unbind(wx.EVT_CHAR, handler=rbl._on_char)
    wx_app.Unbind(wx.EVT_SHOW, handler=rbl._on_show)
    wx_app.Unbind(wx.EVT_CHILD_FOCUS, handler=rbl._on_child_focus)


def _type(control, char, alt=True, ctrl=False):
    """The character through wx's own event, as an unclaimed WM_SYSCHAR comes."""
    event = wx.KeyEvent(wx.wxEVT_CHAR)
    event.SetEventObject(control)
    event.SetAltDown(alt)
    event.SetControlDown(ctrl)
    event.SetUnicodeKey(ord(char))
    return control.GetEventHandler().ProcessEvent(event)


# ── The key ──────────────────────────────────────────────────────────────────

@windows
@pytest.mark.parametrize("label,typed", [
    ("Conteúdo &da notificação", "d"), ("Conteúdo &da notificação", "D"),
    ("Grava&ção", "ç"), ("إش&عار", "ع"), ("R&&D &x", "x")])
def test_the_letter_goes_to_its_group_from_another_part_of_the_window(frame, installed, label, typed):
    field = wx.TextCtrl(frame)
    page = wx.Panel(frame)
    _box(page, "&Outra")
    box = _box(page, label)
    assert _type(field, typed)
    assert frame.focused == [box]


@windows
def test_it_works_inside_a_dialog_which_stops_most_events(frame, installed):
    frame.SetExtraStyle(wx.WS_EX_BLOCK_EVENTS)
    field, box = wx.TextCtrl(frame), _box(frame, "&Dados")
    assert _type(field, "d") and frame.focused == [box]


@windows
@pytest.mark.parametrize("char,alt,ctrl", [("d", False, False), ("d", True, True), ("x", True, False)])
def test_any_other_character_goes_on(frame, installed, char, alt, ctrl):
    """Typing, AltGr, and a letter no group has (it may open a menu)."""
    field = wx.TextCtrl(frame)
    _box(frame, "&Dados")
    assert not _type(field, char, alt, ctrl)
    assert frame.focused == []


def test_a_group_nobody_can_reach_has_no_letter(frame):
    hidden, disabled, page = wx.Panel(frame), wx.Panel(frame), wx.Panel(frame)
    for panel in (hidden, disabled):
        _box(panel, "&Dados")
    hidden.Hide()
    disabled.Disable()
    assert rbl.box_for_letter(frame, "d") is None
    box = _box(page, "&Dados")
    assert rbl.box_for_letter(frame, "d") is box


def test_groups_that_share_a_letter_take_turns(frame):
    first, second = _box(frame, "&Um"), _box(frame, "O&utro")
    assert rbl.box_for_letter(frame, "u", frame) is first
    option = (first.GetChildren() or [first])[0]        # wxWidgets 3.4 focuses the option
    assert rbl.box_for_letter(frame, "u", option) is second
    assert rbl.box_for_letter(frame, "u", second) is first


# ── From a number field ──────────────────────────────────────────────────────

@native
def test_only_the_character_with_alt_is_sent_to_the_control():
    LRESULT = ctypes.c_ssize_t
    sent, passed = [], []
    four = (LRESULT, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, LRESULT)
    send = ctypes.WINFUNCTYPE(*four)(lambda *message: sent.append(message) or 5)
    following = ctypes.WINFUNCTYPE(*four)(lambda *message: passed.append(message) or 6)
    code = rbl._forwarding_code(*(ctypes.cast(f, ctypes.c_void_p).value for f in (send, following)))
    address = system_accessible.load_code(code)
    call = ctypes.WINFUNCTYPE(*four, ctypes.c_size_t, ctypes.c_size_t)(address)
    try:
        assert call(0x10, rbl.WM_SYSCHAR, 0x7FFF12345678, -3, 1, 0x7FFF00000020) == 5
        assert call(0x10, 0x102, 0x64, -3, 1, 0x20) == 6        # WM_CHAR
        assert sent == [(0x7FFF00000020, rbl.WM_SYSCHAR, 0x7FFF12345678, -3)]
        assert passed == [(0x10, 0x102, 0x64, -3)]
    finally:
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint]
        assert kernel32.VirtualFree(address, 0, 0x8000)


@native
def test_the_letter_works_from_a_number_field(frame, installed):
    """The real message, in the field's own window: wx does not forward it."""
    spin, box = wx.SpinCtrl(frame, min=1, max=9), _box(frame, "&Dados")
    for _ in range(3):      # each time it takes the focus: still sent once
        spin.GetEventHandler().ProcessEvent(wx.ChildFocusEvent(spin))
    send = ctypes.WinDLL("user32").SendMessageW
    send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    send.restype = ctypes.c_void_p
    field = send(spin.GetHandle(), rbl._UDM_GETBUDDY, 0, 0)
    assert field and field != spin.GetHandle()
    send(field, rbl.WM_SYSCHAR, ord("d"), 0x20000001)
    assert frame.focused == [box]


def test_without_the_machine_code_only_the_number_field_is_left_out(monkeypatch):
    def refuse():
        raise OSError("no executable memory")
    monkeypatch.setattr(rbl, "_forward", None)
    monkeypatch.setattr(sysconfig, "get_platform", lambda: "win-amd64")
    monkeypatch.setattr(rbl, "_build_forward", refuse)
    rbl.let_letters_out_of(SimpleNamespace())


# ── The speech ───────────────────────────────────────────────────────────────

def _read(hwnd):
    from tests.test_shortcut_annotation import _keyboard_shortcut_windows_reports
    return _keyboard_shortcut_windows_reports(hwnd)


@windows
def test_a_screen_reader_gets_the_letter_as_for_a_check_box(frame):
    page = wx.Panel(frame)
    box, check = _box(page, "Conteúdo &da notificação"), wx.CheckBox(page, label="&Dados")
    plain = _box(page, "Sem letra")
    if system_accessible.needed():
        system_accessible.update_window(frame)
    rbl.announce_letters(frame)
    options = box.GetChildren()
    assert len(options) == 3
    assert [_read(option.GetHandle()) for option in options] == ["Alt+D"] * 3
    assert _read(check.GetHandle()).upper() == "ALT+D"
    assert not any(_read(option.GetHandle()) for option in plain.GetChildren())


def test_another_language_changes_what_is_read_and_nothing_is_written_twice(frame):
    written = []

    def setter(hwnd, text):
        written.append(text)
        return True
    box = _box(frame, "Conteúdo &da notificação")
    rbl.announce_letter(box, setter)
    count = len(written)
    assert count and set(written) == {"Alt+D"}
    rbl.announce_letter(box, setter)
    assert len(written) == count
    box.SetLabel("&Background content")
    rbl.announce_letter(box, setter)
    assert written[count:] == ["Alt+B"] * count
    box.SetLabel("Background content")
    rbl.announce_letter(box, setter)
    assert written[2 * count:] == [""] * count


def test_a_letter_windows_refused_is_tried_again(frame):
    box, tries = _box(frame, "&Dados"), []
    for _ in range(2):
        rbl.announce_letter(box, lambda hwnd, text: tries.append(hwnd) and False)
    assert len(tries) == 2 * (1 + len(box.GetChildren()))


@windows
def test_the_letter_is_there_when_the_window_shows_or_an_option_takes_the_focus(
        frame, installed, monkeypatch):
    seen = []
    monkeypatch.setattr(rbl, "announce_letter", lambda box: seen.append(box))
    box = _box(wx.Panel(frame), "&Dados")
    for _ in range(2):
        rbl._on_show(SimpleNamespace(
            Skip=lambda: None, IsShown=lambda: True, GetEventObject=lambda: frame))
    assert seen == [box]        # once: the main window comes back from the tray often
    option = box.GetChildren()[0]
    option.GetEventHandler().ProcessEvent(wx.ChildFocusEvent(option))
    assert seen == [box, box]


# ── The program ──────────────────────────────────────────────────────────────

def test_a_mac_has_no_alt_letters(monkeypatch):
    monkeypatch.setattr(rbl.sys, "platform", "darwin")
    assert rbl.install(SimpleNamespace(Bind=lambda *args: pytest.fail("bound"))) is False


def test_the_program_installs_it_before_any_window():
    source = pathlib.Path(rbl.__file__).resolve().parents[1] / "main.py"
    calls = {ast.unparse(node.func): node.lineno
             for node in ast.walk(ast.parse(source.read_text(encoding="utf-8")))
             if isinstance(node, ast.Call)}
    assert calls["wx.App"] < calls["radio_box_letters.install"] < calls["MainWindow"]
