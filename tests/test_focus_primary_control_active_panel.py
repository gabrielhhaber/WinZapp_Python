"""Tests for MainWindow._focus_primary_control()'s panel-visibility fix.

The global hotkey's restore_window() always called _focus_primary_control(),
which used to check conversations_list.IsShown() before focusing it. IsShown()
only reflects a widget's own last explicit Show()/Hide() call, not whether an
ancestor is currently hidden — tab-switching (Alt+1/2/4) hides the PANEL
container (conversations_panel.Hide(), status_panel.Hide(), ...) but never
the list widgets inside it, so conversations_list kept reporting
IsShown()==True forever after the last time it was shown. Restoring the
window from tray while Status (or Archived) was the active tab therefore
always yanked NVDA focus back onto the invisible conversations list.
_focus_primary_control() now checks IsShownOnScreen(), which walks the whole
ancestor chain, and picks whichever panel's list is genuinely on screen.

MainWindow is a wx.Frame and cannot be instantiated without a running app, so
the method under test is bound onto a plain stub carrying only the attributes
it touches.
"""

from unittest.mock import Mock

from main import MainWindow


class _Stub:
    """Minimal stand-in for MainWindow for _focus_primary_control()."""

    def __init__(self):
        self.conversations_panel = Mock()
        self.archived_conversations_panel = Mock()
        self.status_panel = Mock()

    _focus_primary_control = MainWindow._focus_primary_control


def _set_visible(stub, *, conversations=False, archived=False, status=False, messages=False):
    stub.conversations_panel.conversations_list.IsShownOnScreen.return_value = conversations
    stub.archived_conversations_panel.conversations_list.IsShownOnScreen.return_value = archived
    stub.status_panel._status_list.IsShownOnScreen.return_value = status
    stub.conversations_panel.messages_list.IsShownOnScreen.return_value = messages


def test_focuses_conversations_list_when_conversations_panel_is_visible():
    stub = _Stub()
    _set_visible(stub, conversations=True)

    stub._focus_primary_control()

    stub.conversations_panel.conversations_list.SetFocus.assert_called_once()
    stub.archived_conversations_panel.conversations_list.SetFocus.assert_not_called()
    stub.status_panel._status_list.SetFocus.assert_not_called()


def test_focuses_status_list_when_status_panel_is_the_one_visible():
    """The bug itself: restoring the window while Status is the active tab
    must focus the status list, not the (invisible) conversations list."""
    stub = _Stub()
    _set_visible(stub, status=True)

    stub._focus_primary_control()

    stub.status_panel._status_list.SetFocus.assert_called_once()
    stub.conversations_panel.conversations_list.SetFocus.assert_not_called()


def test_focuses_archived_list_when_archived_panel_is_the_one_visible():
    stub = _Stub()
    _set_visible(stub, archived=True)

    stub._focus_primary_control()

    stub.archived_conversations_panel.conversations_list.SetFocus.assert_called_once()
    stub.conversations_panel.conversations_list.SetFocus.assert_not_called()
    stub.status_panel._status_list.SetFocus.assert_not_called()


def test_no_panel_visible_does_not_raise_or_focus_anything():
    stub = _Stub()
    _set_visible(stub)

    stub._focus_primary_control()  # must not raise

    stub.conversations_panel.conversations_list.SetFocus.assert_not_called()
    stub.archived_conversations_panel.conversations_list.SetFocus.assert_not_called()
    stub.status_panel._status_list.SetFocus.assert_not_called()
    stub.conversations_panel.messages_list.SetFocus.assert_not_called()


def test_an_open_archived_conversation_focuses_its_message_list():
    """REGRESSION: with an archived conversation open, conversations_panel is
    shown but its conversations_list is hidden, and the archived panel hides
    itself -- so none of the three lists is on screen and focus used to land
    nowhere: arrows did nothing after restoring the window."""
    stub = _Stub()
    _set_visible(stub, messages=True)

    stub._focus_primary_control()

    stub.conversations_panel.messages_list.SetFocus.assert_called_once()


def test_the_message_list_never_outranks_a_visible_navigation_list():
    """The fallback is a last resort. In the ordinary split view both the
    chat list and the message list are on screen, and restoring the window
    must keep landing on the chat list exactly as before."""
    stub = _Stub()
    _set_visible(stub, conversations=True, messages=True)

    stub._focus_primary_control()

    stub.conversations_panel.conversations_list.SetFocus.assert_called_once()
    stub.conversations_panel.messages_list.SetFocus.assert_not_called()


class _RestoreStub(_Stub):
    """Stand-in for _focus_after_restore(): the chat open or not, on screen
    or not."""

    def __init__(self, *, chat_open=True, on_screen=True):
        super().__init__()
        panel = self.conversations_panel
        panel.conversation = {"remoteJid": "1@s.whatsapp.net"} if chat_open else None
        panel.conversation_panel.IsShownOnScreen.return_value = on_screen
        self._focus_primary_control = Mock()

    _focus_after_restore = MainWindow._focus_after_restore


def test_restore_with_a_chat_on_screen_applies_the_focus_setting():
    stub = _RestoreStub()
    stub._focus_after_restore()
    stub.conversations_panel._focus_already_open_conversation.assert_called_once_with()
    stub._focus_primary_control.assert_not_called()


def test_restore_without_an_open_chat_focuses_the_panel_list():
    stub = _RestoreStub(chat_open=False)
    stub._focus_after_restore()
    stub._focus_primary_control.assert_called_once_with()
    stub.conversations_panel._focus_already_open_conversation.assert_not_called()


def test_restore_with_the_open_chat_hidden_behind_another_panel_focuses_that_list():
    # Status tab in front: the conversation stays open but off screen.
    stub = _RestoreStub(on_screen=False)
    stub._focus_after_restore()
    stub._focus_primary_control.assert_called_once_with()
    stub.conversations_panel._focus_already_open_conversation.assert_not_called()


def _run_restore_window(monkeypatch, vb_chosen=None):
    """Run restore_window() on a stub with Win32 stubbed out; returns what it
    queued with wx.CallAfter."""
    import ctypes
    from types import SimpleNamespace
    from main_window import window_lifecycle
    user32 = SimpleNamespace(
        ShowWindow=lambda *a: None, SetForegroundWindow=lambda *a: None,
        GetForegroundWindow=lambda: 0, BringWindowToTop=lambda *a: None,
        SetActiveWindow=lambda *a: None)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(
        user32=user32, kernel32=SimpleNamespace(GetCurrentThreadId=lambda: 1)),
        raising=False)
    queued = []
    monkeypatch.setattr(window_lifecycle.wx, "CallAfter",
                        lambda fn, *a, **k: queued.append(fn))
    monkeypatch.setattr(window_lifecycle.wx, "GetTopLevelWindows", lambda: [],
                        raising=False)
    stub = SimpleNamespace(
        GetHandle=lambda: 123, IsShown=lambda: True,
        _sync_tray_icon_with_setting=lambda: None,
        _sync_online_presence=Mock(), _focus_after_restore=Mock(),
        _focus_primary_control=Mock(), _virtual_buffer_return_jid=vb_chosen)
    window_lifecycle.WindowLifecycleMixin.restore_window(stub)
    return stub, queued


def test_restore_window_queues_the_restore_focus_not_the_bare_list(monkeypatch):
    stub, queued = _run_restore_window(monkeypatch)
    assert stub._focus_after_restore in queued
    assert stub._focus_primary_control not in queued


def test_restore_leaves_focus_to_a_chat_the_virtual_buffer_chose(monkeypatch):
    # Its own open on activation moves focus: one move, no jump. The choice is
    # still pending when restore_window() returns (the open is only queued).
    stub, queued = _run_restore_window(monkeypatch, vb_chosen="2@s.whatsapp.net")
    assert stub._focus_after_restore not in queued
    assert stub._focus_primary_control not in queued


# --- the global shortcut's own setting (Settings > Interface) ---------------

class _ShortcutStub(_RestoreStub):
    def __init__(self, mode, remembered=None, **kwargs):
        super().__init__(**kwargs)
        self.settings = {"user_interface": {"tray_restore_focus": mode}} if mode else {}
        self._focus_before_hide = remembered

    _focus_last_control = MainWindow._focus_last_control


def _control(shown=True, enabled=True):
    return Mock(**{"IsShownOnScreen.return_value": shown, "IsEnabled.return_value": enabled})


def test_shortcut_restore_returns_to_the_control_focused_before_hiding():
    control = _control()
    stub = _ShortcutStub("last_focused", remembered=control)
    stub._focus_after_restore(True)
    control.SetFocus.assert_called_once_with()
    stub._focus_primary_control.assert_not_called()
    stub.conversations_panel._focus_already_open_conversation.assert_not_called()


def test_shortcut_restore_is_last_focused_by_default():
    control = _control()
    stub = _ShortcutStub(None, remembered=control)
    stub._focus_after_restore(True)
    control.SetFocus.assert_called_once_with()


def test_shortcut_restore_can_always_focus_the_chat_list():
    control = _control()
    stub = _ShortcutStub("chat_list", remembered=control, chat_open=True)
    stub._focus_after_restore(True)
    stub._focus_primary_control.assert_called_once_with()
    control.SetFocus.assert_not_called()
    stub.conversations_panel._focus_already_open_conversation.assert_not_called()


def test_shortcut_restore_falls_back_when_the_control_is_gone():
    control = _control(shown=False)
    stub = _ShortcutStub("last_focused", remembered=control)
    stub._focus_after_restore(True)
    control.SetFocus.assert_not_called()
    stub.conversations_panel._focus_already_open_conversation.assert_called_once_with()


def test_shortcut_restore_falls_back_when_the_control_was_destroyed():
    control = Mock()
    control.IsShownOnScreen.side_effect = RuntimeError("wrapped C/C++ object deleted")
    stub = _ShortcutStub("last_focused", remembered=control, chat_open=False)
    stub._focus_after_restore(True)
    stub._focus_primary_control.assert_called_once_with()


def test_the_setting_is_ignored_when_not_restored_by_the_shortcut():
    control = _control()
    stub = _ShortcutStub("chat_list", remembered=control)
    stub._focus_after_restore(False)
    control.SetFocus.assert_not_called()
    stub.conversations_panel._focus_already_open_conversation.assert_called_once_with()
