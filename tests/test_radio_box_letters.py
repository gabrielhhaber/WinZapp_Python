"""ui/radio_box_letters.py: Alt+letter in the caption of a group of options.

Reported in Settings, Notifications: Alt+D did nothing and NVDA never read it. A
first version waited for the letter as a character of the focused control, which
Windows never sends, and only a test that made that event by hand agreed.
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
from tests.locales import registered_locale_codes
from tests.mnemonics import load_strings, mnemonic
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
    wx_app.Unbind(wx.EVT_SHOW, handler=rbl._on_show)
    wx_app.Unbind(wx.EVT_CHILD_FOCUS, handler=rbl._on_child_focus)


@pytest.fixture
def focus(monkeypatch):
    """Say which control has the keyboard, without giving it."""
    def on(control):
        control.GetEventHandler().ProcessEvent(wx.ChildFocusEvent(control))
        monkeypatch.setattr(rbl.wx.Window, "FindFocus", staticmethod(lambda: control))
    return on


# ── Which box a letter leads to ──────────────────────────────────────────────

@pytest.mark.parametrize("label,typed", [
    ("Conteúdo &da notificação", "d"), ("Conteúdo &da notificação", "D"),
    ("Grava&ção", "ç"), ("إش&عار", "ع"), ("R&&D &x", "x")])
def test_the_letter_leads_to_its_group_anywhere_in_the_window(frame, label, typed):
    page = wx.Panel(frame)
    _box(page, "&Outra")
    box = _box(page, label)
    assert rbl.box_for_letter(frame, typed) is box
    assert rbl.box_for_letter(frame, "z") is None and rbl.box_for_letter(frame, "&") is None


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


def test_the_menu_bar_keeps_its_letters(frame):
    bar = wx.MenuBar()
    bar.Append(wx.Menu(), "&File")
    frame.SetMenuBar(bar)
    _box(frame, "&filtra gruppi")
    box = _box(frame, "fi&ltra gruppi")
    assert rbl.box_for_letter(frame, "f") is None
    assert rbl.box_for_letter(frame, "l") is box


#: Captions of the groups in the main window's own panels. A box in a dialog
#: has no menu bar to share the letter with.
MAIN_WINDOW_CAPTIONS = ("conv_filter_label", "channels_show", "communities_groups_filter")


@pytest.mark.parametrize("locale", registered_locale_codes())
def test_no_group_of_the_main_window_has_the_letter_of_a_menu(locale):
    """It would be read on the group and open the menu."""
    strings = load_strings(locale)
    menus = {mnemonic(strings[key]) for key in ("menu_file", "menu_sync", "acc_menu_title", "menu_help")}
    for key in MAIN_WINDOW_CAPTIONS:
        letter = mnemonic(strings[key])
        assert letter is None or letter not in menus, (key, letter)


# ── From Windows' own question ───────────────────────────────────────────────

def _ask(window, letter, command=rbl.SC_KEYMENU, message=rbl.WM_SYSCOMMAND):
    """What Windows sends when no control has the letter."""
    send = ctypes.WinDLL("user32").SendMessageW
    send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    send(window.GetHandle(), message, command, ord(letter))


@native
@pytest.mark.parametrize("asked", ["frame", "page", "field"])
def test_a_letter_without_an_owner_goes_to_its_group(frame, installed, focus, asked):
    """Whichever window Windows asks; from a number field it is the window
    around it, never the field."""
    page = wx.Panel(frame)
    field, box = wx.SpinCtrl(page, min=1, max=9), _box(page, "&Dados")
    for _ in range(3):      # each time it takes the focus: still one answer
        focus(field)
    _ask({"frame": frame, "page": page, "field": field}[asked], "d")
    assert frame.focused == [box]


@native
def test_it_works_inside_a_dialog_which_stops_most_events(frame, installed, focus):
    frame.SetExtraStyle(wx.WS_EX_BLOCK_EVENTS)
    field, box = wx.TextCtrl(frame), _box(frame, "&Dados")
    focus(field)
    _ask(frame, "d")
    assert frame.focused == [box]


@native
def test_only_that_question_reaches_python():
    """The rest of a window's messages never wait for the interpreter."""
    result = ctypes.c_ssize_t
    asked, passed = [], []
    six = (result, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, result, ctypes.c_size_t, ctypes.c_size_t)
    callback = ctypes.WINFUNCTYPE(*six)(lambda *message: asked.append(message[:4]) or 5)
    following = ctypes.WINFUNCTYPE(*six[:5])(lambda *message: passed.append(message) or 6)
    code = rbl._filter_code(*(ctypes.cast(f, ctypes.c_void_p).value for f in (callback, following)))
    address = system_accessible.load_code(code)
    call = ctypes.WINFUNCTYPE(*six)(address)
    question = (0x7FFF00000010, 0x112, 0xF100, 0x64)
    others = [(0x10, 0x112, 0xF100, 0),             # Alt alone, F10
              (0x10, 0x112, 0xF100, 0x20),          # Alt+Space
              (0x10, 0x112, 0xF060, 0x640064),      # SC_CLOSE with the mouse
              (0x10, 0x106, 0xF100, 0x64),
              (0x7FFF00000010, 0x0F, 0x7FFF12345678, -3)]
    try:
        assert call(*question, 1, 2) == 5
        assert call(0x10, 0x112, 0xF10F, 0x639, 1, 2) == 5  # the low four bits are Windows' own
        assert [call(*other, 1, 2) for other in others] == [6] * len(others)
        assert asked == [question, (0x10, 0x112, 0xF10F, 0x639)]
        assert passed == others
    finally:
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint]
        assert kernel32.VirtualFree(address, 0, 0x8000)


def test_an_error_leaves_the_key_to_windows(monkeypatch):
    def fail():
        raise RuntimeError("deleted")
    monkeypatch.setattr(rbl.wx.Window, "FindFocus", staticmethod(fail))
    assert rbl.go_to_letter("d") is False
    monkeypatch.setattr(rbl.wx.Window, "FindFocus", staticmethod(lambda: None))
    assert rbl.go_to_letter("d") is False


def test_without_the_machine_code_nothing_else_changes(monkeypatch):
    def refuse():
        raise OSError("no executable memory")
    monkeypatch.setattr(rbl, "_watch", None)
    monkeypatch.setattr(sysconfig, "get_platform", lambda: "win-amd64")
    monkeypatch.setattr(rbl, "_build_watch", refuse)
    rbl.watch_letters_from(SimpleNamespace())


# ── The speech ───────────────────────────────────────────────────────────────

def _read(hwnd):
    """(shortcut, description) a screen reader gets for the window."""
    from comtypes import COMError
    from comtypes.automation import VARIANT
    from tests.test_shortcut_annotation import _accessibility_object

    accessible = _accessibility_object(hwnd)

    def read(method):
        try:
            return getattr(accessible, method)(VARIANT(0)) or ""
        except COMError:
            return ""
    return read("get_accKeyboardShortcut"), read("get_accDescription")


@windows
def test_a_screen_reader_gets_the_letter_with_the_group(frame):
    """The description is the part NVDA reads when the focus enters a group.
    The options do not repeat it at every arrow."""
    page = wx.Panel(frame)
    box, plain = _box(page, "Conteúdo &da notificação"), _box(page, "Sem letra")
    if system_accessible.needed():
        system_accessible.update_window(frame)
    rbl.announce_letters(frame)
    assert _read(box.GetHandle()) == ("Alt+D", "Alt+D")
    assert _read(plain.GetHandle()) == ("", "")
    assert [_read(option.GetHandle()) for option in box.GetChildren()] == [("", "")] * len(box.GetChildren())


def _recorder(written, accept=True):
    def setter(hwnd, text):
        written.append(text)
        return accept
    return setter


def test_another_language_changes_what_is_read_and_nothing_is_written_twice(frame):
    written = []
    box = _box(frame, "Conteúdo &da notificação")
    for label, expected in (("Conteúdo &da notificação", ["Alt+D"] * 2),
                            ("Conteúdo &da notificação", []),
                            ("&Background content", ["Alt+B"] * 2),
                            ("Background content", [""] * 2)):
        written.clear()
        box.SetLabel(label)
        rbl.announce_letter(box, _recorder(written))
        assert written == expected


def test_a_letter_windows_refused_is_tried_again(frame):
    box, written = _box(frame, "&Dados"), []
    for _ in range(2):
        rbl.announce_letter(box, _recorder(written, accept=False))
    assert written == ["Alt+D"] * 2


def test_the_letter_never_replaces_the_shortcut_of_a_command(frame):
    """The chat filter: Alt+Shift+F, which the user can change."""
    from ui.accessible import AccessibleConversationFilter
    from ui.shortcut_annotation import annotate_shortcut
    box, written = _box(frame, "&Filtrar conversas"), []
    assert annotate_shortcut(box, AccessibleConversationFilter(), _recorder(written))
    rbl.announce_letter(box, _recorder(written))
    assert written == ["Alt+Shift+F"] * 2


@windows
def test_the_shortcut_of_the_chat_filter_is_read_with_the_group(frame):
    """As it is and after the user changes it, with nothing standing in for
    what writes it."""
    from ui.shortcut_annotation import annotate_shortcut, refresh_shortcut_annotations

    class Filter(wx.Accessible):
        shortcut = "Alt+Shift+F"

        def GetKeyboardShortcut(self, childId):
            return wx.ACC_OK, self.shortcut

    frame.settings, frame.i18n = {}, object()     # what makes it the main window
    box, accessible = _box(frame, "&Filtrar conversas"), Filter()
    assert annotate_shortcut(box, accessible)
    rbl.announce_letters(frame)
    assert _read(box.GetHandle()) == ("Alt+Shift+F",) * 2
    accessible.shortcut = "Ctrl+J"
    refresh_shortcut_annotations(frame)
    assert _read(box.GetHandle()) == ("Ctrl+J",) * 2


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
