"""A control's keyboard shortcut announced by Windows' direct annotation.

With NVDA, Tab onto a button that had a wx.Accessible took 43-46 ms to speech
in a WinZapp just opened, against 21-24 ms once annotated instead (and
126-174 ms after five hours open), though the class only supplied the
shortcut. ui.shortcut_annotation gives the screen reader the same shortcut and
leaves the control its standard accessibility object.
"""
import ctypes
import sys
from ctypes import POINTER, byref, c_long, wintypes
from types import SimpleNamespace

import pytest

from core.keyboard_shortcuts import SECTION
from tests.conftest import destroy_now, hidden_frame
from ui import shortcut_annotation, system_accessible
from ui.accessible import (
    AccessibleConversationFilter, AccessibleEmojiButton, AccessibleMessagesListControl,
    AccessibleRecordVoiceMessage, AccessibleSearchConversations, CompatListBoxMessagesCtrl,
)
from ui.shortcut_annotation import (
    annotate_name, annotate_shortcut, refresh_shortcut_annotations,
)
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

    assert annotate_shortcut(control, AccessibleEmojiButton(), setter=setter)

    assert written == [(4321, "shortcut_key_control+.")]
    assert control.accessible is None


def test_no_main_window_writes_the_class_fallback():
    written, setter = _recorder()

    assert annotate_shortcut(_Control(), AccessibleEmojiButton(), setter=setter)

    assert written == [(4321, "Ctrl+.")]


def test_a_class_with_its_own_arguments_is_asked_the_same_way():
    """The recording buttons share one class and differ by constructor."""
    written, setter = _recorder()
    window = _window({"messages.ID_CTRL_SHIFT_H": [CTRL, ord("K")]})

    annotate_shortcut(_Control(window, 1), AccessibleRecordVoiceMessage("Ctrl+R"), setter=setter)
    annotate_shortcut(_Control(window, 2), AccessibleRecordVoiceMessage(
        "Ctrl+Shift+H", ("messages.ID_CTRL_SHIFT_H",)), setter=setter)

    assert written == [(1, "shortcut_key_control+R"), (2, "shortcut_key_control+K")]


def test_a_refused_annotation_installs_the_accessible_instead():
    """Windows refusing must not leave the button without its shortcut."""
    written, setter = _recorder(accept=False)
    window = _window()
    control = _Control(window)
    accessible = AccessibleEmojiButton()

    assert not annotate_shortcut(control, accessible, setter=setter)

    assert control.accessible is accessible
    assert not hasattr(accessible, "_annotated_control")
    assert not getattr(window, "_shortcut_annotations", None)


def test_a_rebound_shortcut_is_written_again_and_an_unchanged_one_is_not():
    written, setter = _recorder()
    window = _window()
    control = _Control(window)
    annotate_shortcut(control, AccessibleEmojiButton(), setter=setter)

    refresh_shortcut_annotations(window, setter=setter)
    assert len(written) == 1  # same text: Windows is not asked again

    window.settings[SECTION]["messages.ID_CTRL_PERIOD"] = [CTRL | SHIFT, ord("E")]
    refresh_shortcut_annotations(window, setter=setter)

    assert written[-1] == (4321, "shortcut_key_control+shortcut_key_shift+E")


def test_an_unassigned_shortcut_is_written_as_empty():
    written, setter = _recorder()
    window = _window({"messages.ID_CTRL_PERIOD": None})

    annotate_shortcut(_Control(window), AccessibleEmojiButton(), setter=setter)

    assert written == [(4321, "")]


def test_a_control_that_is_gone_is_forgotten():
    written, setter = _recorder()
    window = _window()
    control = _Control(window)
    annotate_shortcut(control, AccessibleEmojiButton(), setter=setter)
    del control

    refresh_shortcut_annotations(window, setter=setter)

    assert window._shortcut_annotations == []


def test_refreshing_every_shortcut_refreshes_the_annotations(monkeypatch):
    """The path a new binding or another language takes."""
    written, setter = _recorder()
    window = _window()
    control = _Control(window)
    annotate_shortcut(control, AccessibleEmojiButton(), setter=setter)
    monkeypatch.setattr(shortcut_annotation, "set_keyboard_shortcut", setter)
    window.settings[SECTION]["messages.ID_CTRL_PERIOD"] = [CTRL, ord("J")]

    refresh_shortcuts(window)

    assert written[-1] == (4321, "shortcut_key_control+J")


# ── The real thing: Windows hands the annotation back ──────────────────────

def _accessibility_object(hwnd):
    """The object Windows hands a screen reader for the control."""
    from comtypes import BSTR, COMMETHOD, GUID, HRESULT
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
    return accessible


def _keyboard_shortcut_windows_reports(hwnd):
    """What a screen reader reads: accKeyboardShortcut of the control's
    accessibility object (None when it has none)."""
    from comtypes import COMError
    from comtypes.automation import VARIANT

    try:
        return _accessibility_object(hwnd).get_accKeyboardShortcut(VARIANT(0))
    except COMError:
        return None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows accessibility API")
def test_windows_reports_the_annotated_shortcut(wx_app):
    import wx

    frame = hidden_frame()
    try:
        button = wx.Button(frame, label="Emoji")
        plain = wx.Button(frame, label="Emoji")

        assert annotate_shortcut(button, AccessibleEmojiButton())
        if system_accessible.needed():      # what every window of the app gets
            system_accessible.update_window(frame)

        assert _keyboard_shortcut_windows_reports(button.GetHandle()) == "Ctrl+."
        assert not _keyboard_shortcut_windows_reports(plain.GetHandle())
        # The point of it all: no wx.Accessible answering for the control, not
        # even the one wxWidgets 3.4 makes once a screen reader asks.
        assert button.GetAccessible() is None
    finally:
        destroy_now(frame)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows accessibility API")
def test_windows_reports_it_for_a_text_field_and_a_radio_box_too(wx_app):
    """The other two kinds of control that carry a shortcut-only class."""
    import wx

    frame = hidden_frame()
    try:
        field = wx.TextCtrl(frame)
        radio = wx.RadioBox(frame, label="Filter", choices=["All", "Unread"])

        assert annotate_shortcut(field, AccessibleSearchConversations("Ctrl+F"))
        assert annotate_shortcut(radio, AccessibleConversationFilter())

        assert _keyboard_shortcut_windows_reports(field.GetHandle()) == "Ctrl+F"
        assert _keyboard_shortcut_windows_reports(radio.GetHandle()) == "Alt+Shift+F"
        # The options too: NVDA does not read the shortcut of a group.
        assert radio.GetChildren()
        assert {_keyboard_shortcut_windows_reports(option.GetHandle())
                for option in radio.GetChildren()} == {"Alt+Shift+F"}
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


# ── The name of the messages list ──────────────────────────────────────────

def test_the_name_the_class_reports_is_written_to_the_control():
    written, setter = _recorder()
    control = _Control()

    assert annotate_name(control, AccessibleMessagesListControl("Mensagens"), setter=setter)

    assert written == [(4321, "Mensagens")]
    assert control.accessible is None


def test_a_name_that_changed_is_written_again():
    """Another language: the caller updates the label and annotates again."""
    written, setter = _recorder()
    control = _Control()
    accessible = AccessibleMessagesListControl("Mensagens")
    annotate_name(control, accessible, setter=setter)

    accessible._label = "Messages"
    assert annotate_name(control, accessible, setter=setter)

    assert written[-1] == (4321, "Messages")
    assert control.accessible is None


def test_a_refused_name_installs_the_accessible_once():
    written, setter = _recorder(accept=False)
    control = _Control()
    accessible = AccessibleMessagesListControl("Mensagens")

    assert not annotate_name(control, accessible, setter=setter)
    assert control.accessible is accessible

    # Installed, it answers with its own current label: nothing to write.
    control.accessible = None
    assert not annotate_name(control, accessible, setter=setter)
    assert control.accessible is None
    assert len(written) == 1


_ROLE_SYSTEM_LIST = 0x21


def _name_and_role_windows_reports(hwnd, child=0):
    from comtypes.automation import VARIANT

    accessible = _accessibility_object(hwnd)
    return accessible.get_accName(VARIANT(child)), accessible.get_accRole(VARIANT(child))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows accessibility API")
def test_windows_reports_the_annotated_name_of_both_message_lists(wx_app):
    """All AccessibleMessagesListControl gave the list: the name, and the role
    the plain control has anyway. The rows keep their own text."""
    import wx

    frame = hidden_frame()
    try:
        classic = wx.ListCtrl(frame, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        classic.InsertColumn(0, "Mensagens", width=360)
        classic.InsertItem(0, "first message")
        listbox = CompatListBoxMessagesCtrl(frame)
        listbox.InsertColumn(0, "Mensagens", width=360)
        listbox.InsertItem(0, "first message")

        for control in (classic, listbox):
            assert annotate_name(control, AccessibleMessagesListControl("Mensagens"))

            hwnd = control.GetHandle()
            assert _name_and_role_windows_reports(hwnd) == ("Mensagens", _ROLE_SYSTEM_LIST)
            assert _name_and_role_windows_reports(hwnd, child=1)[0] == "first message"
            assert control.GetAccessible() is None
    finally:
        destroy_now(frame)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows accessibility API")
def test_windows_reports_the_list_name_in_the_new_language(wx_app):
    import wx

    frame = hidden_frame()
    try:
        control = wx.ListCtrl(frame, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        accessible = AccessibleMessagesListControl("Mensagens")
        assert annotate_name(control, accessible)

        accessible._label = "Messages"
        assert annotate_name(control, accessible)

        assert _name_and_role_windows_reports(control.GetHandle())[0] == "Messages"
    finally:
        destroy_now(frame)
