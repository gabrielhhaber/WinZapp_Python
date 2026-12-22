"""A control's keyboard shortcut announced by Windows' direct annotation.

A control with a wx.Accessible spoke about 100 ms later on Tab with NVDA than
one without (130 ms against 30 ms on the Emoji button), though the class only
supplied the shortcut. ui.shortcut_annotation gives the screen reader the same
shortcut and leaves the control its standard accessibility object.
"""
import ctypes
import sys
from ctypes import POINTER, byref, c_long, wintypes
from types import SimpleNamespace

import pytest

from core.keyboard_shortcuts import SECTION
from tests.conftest import destroy_now, hidden_frame
from ui import shortcut_annotation
from ui.accessible import AccessibleEmojiButton
from ui.shortcut_annotation import annotate_shortcut, refresh_shortcut_annotations
from ui.shortcut_bindings import refresh_shortcuts

CTRL, SHIFT = 2, 4


class _I18n:
    def t(self, key, **_):
        return key


class _Control:
    """What annotate_shortcut touches on a control, and nothing of wx."""

    def __init__(self, window=None, handle=4321):
        self.main_window = window
        self.handle = handle
        self.accessible = None

    def GetHandle(self):
        return self.handle

    def GetParent(self):
        return None

    def SetAccessible(self, accessible):
        self.accessible = accessible


def _window(overrides=None):
    return SimpleNamespace(settings={SECTION: overrides or {}}, i18n=_I18n())


def _recorder(accept=True):
    written = []

    def setter(hwnd, text):
        written.append((hwnd, text))
        return accept
    return written, setter


def test_the_default_binding_is_written_to_the_control():
    written, setter = _recorder()
    control = _Control(_window())

    assert annotate_shortcut(control, "Ctrl+.", AccessibleEmojiButton.CANDIDATES, setter=setter)

    assert written == [(4321, "shortcut_key_control+.")]
    assert control.accessible is None


def test_no_main_window_writes_the_fallback():
    written, setter = _recorder()

    assert annotate_shortcut(_Control(), "Ctrl+.", AccessibleEmojiButton.CANDIDATES, setter=setter)

    assert written == [(4321, "Ctrl+.")]


def test_a_refused_annotation_installs_the_accessible_instead():
    """Windows refusing must not leave the button without its shortcut."""
    written, setter = _recorder(accept=False)
    window = _window()
    control = _Control(window)

    assert not annotate_shortcut(control, "Ctrl+.", AccessibleEmojiButton.CANDIDATES,
                                 accessible=lambda: "the old accessible", setter=setter)

    assert control.accessible == "the old accessible"
    assert not getattr(window, "_shortcut_annotations", None)


def test_a_rebound_shortcut_is_written_again_and_an_unchanged_one_is_not():
    written, setter = _recorder()
    window = _window()
    control = _Control(window)
    annotate_shortcut(control, "Ctrl+.", AccessibleEmojiButton.CANDIDATES, setter=setter)

    refresh_shortcut_annotations(window, setter=setter)
    assert len(written) == 1  # same text: Windows is not asked again

    window.settings[SECTION]["messages.ID_CTRL_PERIOD"] = [CTRL | SHIFT, ord("E")]
    refresh_shortcut_annotations(window, setter=setter)

    assert written[-1] == (4321, "shortcut_key_control+shortcut_key_shift+E")


def test_an_unassigned_shortcut_is_written_as_empty():
    written, setter = _recorder()
    window = _window({"messages.ID_CTRL_PERIOD": None})

    annotate_shortcut(_Control(window), "Ctrl+.", AccessibleEmojiButton.CANDIDATES, setter=setter)

    assert written == [(4321, "")]


def test_a_control_that_is_gone_is_forgotten():
    written, setter = _recorder()
    window = _window()
    control = _Control(window)
    annotate_shortcut(control, "Ctrl+.", AccessibleEmojiButton.CANDIDATES, setter=setter)
    del control

    refresh_shortcut_annotations(window, setter=setter)

    assert window._shortcut_annotations == []


def test_refreshing_every_shortcut_refreshes_the_annotations(monkeypatch):
    """The path a new binding or another language takes."""
    written, setter = _recorder()
    window = _window()
    control = _Control(window)
    annotate_shortcut(control, "Ctrl+.", AccessibleEmojiButton.CANDIDATES, setter=setter)
    monkeypatch.setattr(shortcut_annotation, "set_keyboard_shortcut", setter)
    window.settings[SECTION]["messages.ID_CTRL_PERIOD"] = [CTRL, ord("J")]

    refresh_shortcuts(window)

    assert written[-1] == (4321, "shortcut_key_control+J")


def test_the_emoji_button_is_annotated_not_given_an_accessible():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "client/ui/conversations.py").read_text(encoding="utf-8")

    assert "annotate_shortcut(self._emoji_btn" in source
    assert "self._emoji_btn.SetAccessible(" not in source


# ── The real thing: Windows hands the annotation back ──────────────────────

def _keyboard_shortcut_windows_reports(hwnd):
    """What a screen reader reads: accKeyboardShortcut of the control's
    accessibility object (None when it has none)."""
    from comtypes import BSTR, COMMETHOD, GUID, HRESULT, COMError
    from comtypes.automation import IDispatch, VARIANT

    text = (["in"], VARIANT, "child"), (["out"], POINTER(BSTR), "text")

    class IAccessible(IDispatch):
        _iid_ = GUID("{618736E0-3C3D-11CF-810C-00AA00389B71}")
        _methods_ = [  # the vtable, in its order, as far as the shortcut
            COMMETHOD([], HRESULT, "get_accParent", (["out"], POINTER(POINTER(IDispatch)), "p")),
            COMMETHOD([], HRESULT, "get_accChildCount", (["out"], POINTER(c_long), "p")),
            COMMETHOD([], HRESULT, "get_accChild", (["in"], VARIANT, "child"),
                      (["out"], POINTER(POINTER(IDispatch)), "p")),
            COMMETHOD([], HRESULT, "get_accName", *text),
            COMMETHOD([], HRESULT, "get_accValue", *text),
            COMMETHOD([], HRESULT, "get_accDescription", *text),
            COMMETHOD([], HRESULT, "get_accRole", (["in"], VARIANT, "child"), (["out"], POINTER(VARIANT), "p")),
            COMMETHOD([], HRESULT, "get_accState", (["in"], VARIANT, "child"), (["out"], POINTER(VARIANT), "p")),
            COMMETHOD([], HRESULT, "get_accHelp", *text),
            COMMETHOD([], HRESULT, "get_accHelpTopic", (["out"], POINTER(BSTR), "file"),
                      (["in"], VARIANT, "child"), (["out"], POINTER(c_long), "topic")),
            COMMETHOD([], HRESULT, "get_accKeyboardShortcut", *text),
        ]

    oleacc = ctypes.windll.oleacc
    oleacc.AccessibleObjectFromWindow.argtypes = [
        wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    oleacc.AccessibleObjectFromWindow.restype = ctypes.c_long
    accessible = POINTER(IAccessible)()
    result = oleacc.AccessibleObjectFromWindow(
        hwnd, 0xFFFFFFFC, byref(IAccessible._iid_), byref(accessible))
    assert result == 0, hex(result & 0xFFFFFFFF)
    try:
        return accessible.get_accKeyboardShortcut(VARIANT(0))
    except COMError:
        return None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows accessibility API")
def test_windows_reports_the_annotated_shortcut(wx_app):
    import wx

    frame = hidden_frame()
    try:
        button = wx.Button(frame, label="Emoji")
        plain = wx.Button(frame, label="Emoji")

        assert annotate_shortcut(button, "Ctrl+.", AccessibleEmojiButton.CANDIDATES,
                                 accessible=AccessibleEmojiButton)

        assert _keyboard_shortcut_windows_reports(button.GetHandle()) == "Ctrl+."
        assert not _keyboard_shortcut_windows_reports(plain.GetHandle())
        # The point of it all: no wx.Accessible answering for the control.
        assert button.GetAccessible() is None
    finally:
        destroy_now(frame)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows accessibility API")
def test_windows_reports_a_changed_annotation(wx_app):
    import wx

    frame = hidden_frame()
    try:
        button = wx.Button(frame, label="Emoji")
        hwnd = button.GetHandle()

        assert shortcut_annotation.set_keyboard_shortcut(hwnd, "Ctrl+.")
        assert shortcut_annotation.set_keyboard_shortcut(hwnd, "Ctrl+Shift+E")

        assert _keyboard_shortcut_windows_reports(hwnd) == "Ctrl+Shift+E"
    finally:
        destroy_now(frame)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows accessibility API")
def test_windows_reports_no_shortcut_once_it_is_unassigned(wx_app):
    import wx

    frame = hidden_frame()
    try:
        button = wx.Button(frame, label="Emoji")
        hwnd = button.GetHandle()

        assert shortcut_annotation.set_keyboard_shortcut(hwnd, "Ctrl+.")
        assert shortcut_annotation.set_keyboard_shortcut(hwnd, "")

        assert not _keyboard_shortcut_windows_reports(hwnd)
    finally:
        destroy_now(frame)
