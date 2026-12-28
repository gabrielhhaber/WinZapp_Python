"""Quitting while messages still wait in the send queue asks first.

The queue lives in memory only: a message that has not gone out when WinZapp
exits is lost. A person who asked to exit is told, with the default (and
Escape) keeping WinZapp open. Hiding to the tray, the system ending the
session and WinZapp's own quits never ask. No window opens here:
wx.MessageDialog is replaced.
"""

import inspect
import types

import pytest
import wx

from main_window import close_action
from main_window.close_action import confirm_exit_with_unsent, unsent_message_count


class _Queue:
    def __init__(self, count):
        self._count = count

    def pending_count(self):
        if isinstance(self._count, Exception):
            raise self._count
        return self._count


@pytest.mark.parametrize("queue, expected", [
    (None, 0), (_Queue(0), 0), (_Queue(3), 3), (_Queue(-2), 0),
    (_Queue(RuntimeError("queue gone")), 0)])
def test_the_count_never_gets_in_the_way(queue, expected):
    assert unsent_message_count(queue) == expected


class _Dialog:
    created = []

    def __init__(self, parent, message, title, style):
        self.parent, self.message, self.title, self.style = parent, message, title, style
        self.labels = None
        self.destroyed = False
        self.answer = wx.ID_CANCEL
        self.raises = False
        _Dialog.created.append(self)

    def SetOKCancelLabels(self, ok, cancel):
        self.labels = (ok, cancel)

    def ShowModal(self):
        if self.raises:
            raise RuntimeError("dialog failed")
        return self.answer

    def Destroy(self):
        self.destroyed = True


class _Window:
    def __init__(self, count, hidden=False):
        self.message_queue = _Queue(count)
        self.i18n = types.SimpleNamespace(t=lambda key: key)
        self._window_hidden = hidden
        self.spoken = []

    def IsShown(self):
        return True  # tray hiding uses SW_HIDE, which wx does not see

    def output(self, text, interrupt=False):
        self.spoken.append((text, interrupt))


@pytest.fixture
def dialogs(monkeypatch):
    _Dialog.created = []
    monkeypatch.setattr(close_action.wx, "MessageDialog", _Dialog)
    return _Dialog


def test_nothing_waiting_exits_without_a_question(dialogs):
    assert confirm_exit_with_unsent(_Window(0)) is True
    assert dialogs.created == []


def test_a_window_without_a_queue_exits_without_a_question(dialogs):
    window = types.SimpleNamespace()
    assert confirm_exit_with_unsent(window) is True
    assert dialogs.created == []


def test_the_question_defaults_to_keeping_the_window_open(dialogs):
    window = _Window(2)
    assert confirm_exit_with_unsent(window) is False
    dialog = dialogs.created[0]
    assert dialog.style & wx.CANCEL_DEFAULT
    assert dialog.style & wx.ICON_WARNING
    assert dialog.labels == ("exit_unsent_exit", "exit_unsent_keep")
    assert dialog.title == "exit_unsent_title"
    assert dialog.destroyed


def test_the_message_carries_the_count(dialogs):
    window = _Window(7)
    window.i18n = types.SimpleNamespace(t=lambda key: key + " {count}")
    confirm_exit_with_unsent(window)
    assert dialogs.created[0].message == "exit_unsent_message 7"


def test_only_the_exit_button_lets_it_go(dialogs, monkeypatch):
    original = _Dialog.__init__

    def _ok(self, *args):
        original(self, *args)
        self.answer = wx.ID_OK

    monkeypatch.setattr(_Dialog, "__init__", _ok)
    assert confirm_exit_with_unsent(_Window(1)) is True


def test_a_failing_dialog_is_still_destroyed(dialogs, monkeypatch):
    original = _Dialog.__init__

    def _boom(self, *args):
        original(self, *args)
        self.raises = True

    monkeypatch.setattr(_Dialog, "__init__", _boom)
    with pytest.raises(RuntimeError):
        confirm_exit_with_unsent(_Window(1))
    assert dialogs.created[0].destroyed


@pytest.mark.parametrize("leave", [True, False])
def test_a_tray_hidden_window_asks_in_front_and_aloud(dialogs, monkeypatch, leave):
    asked = []

    def _choice_box(main_window, message, title, yes_label, no_label, announce=None):
        asked.append((main_window, message, title, yes_label, no_label))
        announce()
        return leave

    monkeypatch.setattr(close_action, "choice_box", _choice_box)
    window = _Window(1, hidden=True)
    assert confirm_exit_with_unsent(window) is leave
    # "Exit" is the first button: choice_box's default and Escape are the other.
    assert asked == [(window, "exit_unsent_message", "exit_unsent_title",
                      "exit_unsent_exit", "exit_unsent_keep")]
    assert window.spoken == [("exit_unsent_message", True)]
    assert dialogs.created == []


def test_a_shown_window_owns_the_dialog(dialogs):
    window = _Window(1)
    confirm_exit_with_unsent(window)
    assert dialogs.created[0].parent is window


# -- where it is asked ------------------------------------------------------

class _Event:
    def __init__(self, can_veto=True):
        self.vetoed, self._can_veto = False, can_veto

    def CanVeto(self):
        return self._can_veto

    def Veto(self):
        self.vetoed = True


class _Closing:
    def __init__(self, action, tray=True):
        self.settings = {"general": {"close_action": action}}
        self.tray_icon = types.SimpleNamespace(update_tooltip=lambda: None) if tray else None
        self.exited = self.locked = self._window_hidden = False

    def lock_chat_vault(self, **kwargs):
        self.locked = True

    def real_exit(self):
        self.exited = True

    def Hide(self):
        pass

    def GetHandle(self):
        return 0

    def _sync_online_presence(self):
        pass

    def _remember_focus_before_hide(self):
        pass



def _close(monkeypatch, window, event, allowed):
    from main_window import window_lifecycle as wl
    asked = []
    monkeypatch.setattr(wl, "stop_typing_sound", lambda w: None)
    monkeypatch.setattr(wl, "confirm_exit_with_unsent",
                        lambda w: asked.append(1) or allowed)
    wl.WindowLifecycleMixin._on_close(window, event)
    return asked


def test_closing_to_exit_with_unsent_messages_can_be_called_off(monkeypatch):
    window, event = _Closing("exit"), _Event()
    asked = _close(monkeypatch, window, event, allowed=False)
    assert asked and event.vetoed
    assert not window.exited and not window.locked


def test_closing_to_exit_goes_on_when_allowed(monkeypatch):
    window, event = _Closing("exit"), _Event()
    asked = _close(monkeypatch, window, event, allowed=True)
    assert asked and window.exited and not event.vetoed


def test_hiding_to_the_tray_never_asks(monkeypatch):
    window, event = _Closing("background"), _Event()
    monkeypatch.setattr("ctypes.windll.user32.ShowWindow", lambda *a: 0, raising=False)
    asked = _close(monkeypatch, window, event, allowed=False)
    assert not asked and not window.exited


def test_a_close_that_cannot_be_vetoed_never_asks(monkeypatch):
    window, event = _Closing("exit"), _Event(can_veto=False)
    asked = _close(monkeypatch, window, event, allowed=False)
    assert not asked and window.exited


def test_exit_from_the_menu_or_tray_stops_when_declined(monkeypatch):
    from main_window import window_chrome as wc

    class _Window:
        def __getattr__(self, name):
            raise AssertionError(f"touched {name} after a declined exit")

    monkeypatch.setattr(wc, "confirm_exit_with_unsent", lambda w: False)
    wc.WindowChromeMixin.quit_all_accounts(_Window())


def test_closing_the_current_account_stops_when_declined(monkeypatch):
    from main_window import window_chrome as wc

    class _Window:
        global_dir, account_id = "G", "me"

        def __getattr__(self, name):
            raise AssertionError(f"touched {name} after a declined exit")

    monkeypatch.setattr(wc, "confirm_exit_with_unsent", lambda w, **k: False)
    wc.WindowChromeMixin._close_current_account(_Window())


@pytest.mark.parametrize("module, names", [
    ("main_window.session_lifecycle", ("_on_query_end_session", "_on_end_session")),
    ("main_window.window_lifecycle", ("real_exit", "hide_to_tray")),
])
def test_windows_shutdown_and_internal_quits_are_never_blocked(module, names):
    """A question there could hold Windows' shutdown or a quit WinZapp chose."""
    import importlib
    mod = importlib.import_module(module)
    for cls in vars(mod).values():
        if not inspect.isclass(cls):
            continue
        for name in names:
            func = vars(cls).get(name)
            if func is not None:
                assert "confirm_exit_with_unsent" not in inspect.getsource(func), name


# -- a voice message being recorded ---------------------------------------------

class _Panel:
    def __init__(self, recording=False, starting=False, paused=False, system=False):
        self._is_recording = recording
        self._recording_starting = starting
        self._recording_paused = paused
        self._system_audio_session = {"stopped": False} if system else None
        self.calls = []

    def _cancel_active_recording(self):
        self.calls.append("cancel")
        self._is_recording = False

    def _stop_recorded_audio_preview(self):
        self.calls.append("preview")

    def _cleanup_recorded_audio_temp_file(self):
        self.calls.append("temp")


def _recording_window(panel, unsent=0, **extra):
    window = _Window(unsent)
    window.conversations_panel = panel
    for k, v in extra.items():
        setattr(window, k, v)
    return window


def _answer(*answers):
    """The next dialogs answer in turn (restored by the returned function)."""
    answers = list(answers)
    original = _Dialog.ShowModal

    def show(self):
        self.answer = answers.pop(0)
        return self.answer
    _Dialog.ShowModal = show
    return lambda: setattr(_Dialog, "ShowModal", original)


def test_nobody_recording_adds_no_question(dialogs):
    window = _recording_window(_Panel())
    assert confirm_exit_with_unsent(window) is True and dialogs.created == []


@pytest.mark.parametrize("kind", [dict(recording=True), dict(recording=True, paused=True),
                                  dict(starting=True), dict(system=True)])
def test_a_recording_in_any_state_is_asked_about_with_cancel_as_default(dialogs, kind):
    panel = _Panel(**kind)
    window = _recording_window(panel)
    undo = _answer(wx.ID_CANCEL)
    try:
        assert confirm_exit_with_unsent(window) is False
    finally:
        undo()
    dialog = dialogs.created[0]
    assert dialog.style & wx.CANCEL_DEFAULT and dialog.destroyed
    assert dialog.message == "exit_recording_message" and panel.calls == []     # nothing discarded
    assert dialog.labels == ("exit_recording_discard", "cancel")


def test_discard_and_exit_stops_the_recording_and_removes_its_files(dialogs):
    panel = _Panel(recording=True)
    undo = _answer(wx.ID_OK)
    try:
        assert confirm_exit_with_unsent(_recording_window(panel)) is True
    finally:
        undo()
    assert panel.calls == ["cancel", "preview", "temp"]


def test_cancelling_the_second_dialog_leaves_the_recording_alone(dialogs):
    panel = _Panel(recording=True)
    undo = _answer(wx.ID_OK, wx.ID_CANCEL)
    try:
        assert confirm_exit_with_unsent(_recording_window(panel, unsent=2)) is False
    finally:
        undo()
    assert len(dialogs.created) == 2 and panel.calls == [] and panel._is_recording


def test_both_confirmed_discards_once_at_the_end(dialogs):
    panel = _Panel(recording=True)
    undo = _answer(wx.ID_OK, wx.ID_OK)
    try:
        assert confirm_exit_with_unsent(_recording_window(panel, unsent=1)) is True
    finally:
        undo()
    assert panel.calls.count("cancel") == 1


def test_a_failing_panel_does_not_stop_the_others_or_the_exit(dialogs):
    class Broken(_Panel):
        def _cancel_active_recording(self):
            raise RuntimeError("mic")

    good = _Panel(recording=True)
    window = _recording_window(Broken(recording=True))
    window.archived_conversations_panel = good
    undo = _answer(wx.ID_OK)
    try:
        assert confirm_exit_with_unsent(window) is True
    finally:
        undo()
    assert good.calls == ["cancel", "preview", "temp"]


def test_a_panel_that_cannot_answer_never_blocks_the_exit(dialogs):
    class Opaque:
        def __getattr__(self, name):
            raise RuntimeError("gone")

    assert confirm_exit_with_unsent(_recording_window(Opaque())) is True and dialogs.created == []


def test_a_hidden_window_uses_the_announcing_choice_box(monkeypatch, dialogs):
    seen = []
    monkeypatch.setattr(close_action, "choice_box",
                        lambda window, message, title, yes, no, announce=None: seen.append((message, yes, no)) or False)
    window = _recording_window(_Panel(recording=True), _window_hidden=True)
    window.IsShown = lambda: True
    monkeypatch.setattr(close_action, "parent_is_hidden", lambda w: True)
    assert confirm_exit_with_unsent(window) is False
    assert seen == [("exit_recording_message", "exit_recording_discard", "cancel")]


def test_the_recording_questions_never_send_anything():
    assert "_send_voice_message" not in inspect.getsource(close_action)


def test_a_caller_that_can_still_back_out_discards_only_when_it_decides(dialogs):
    panel = _Panel(recording=True)
    window = _recording_window(panel)
    undo = _answer(wx.ID_OK)
    try:
        assert confirm_exit_with_unsent(window, discard=False) is True
    finally:
        undo()
    assert panel.calls == [] and panel._is_recording         # nothing yet
    close_action.discard_recordings(close_action.recording_panels(window))
    assert panel.calls == ["cancel", "preview", "temp"]


def test_closing_the_last_account_then_saying_no_keeps_the_recording(monkeypatch, dialogs):
    from main_window.window_chrome import WindowChromeMixin
    import main_window.window_chrome as chrome
    panel = _Panel(recording=True)
    window = _recording_window(panel)
    window.global_dir, window.account_id = "g", "a"
    window.registry = None
    window._other_running_account_ids = lambda: []
    window.real_exit = lambda: exits.append(1)
    exits = []
    monkeypatch.setattr(chrome.wx, "MessageBox", lambda *a, **k: chrome.wx.NO)
    undo = _answer(wx.ID_OK)
    try:
        WindowChromeMixin._close_current_account(window)
    finally:
        undo()
    assert exits == [] and panel.calls == [] and panel._is_recording
    monkeypatch.setattr(chrome.wx, "MessageBox", lambda *a, **k: chrome.wx.YES)
    undo = _answer(wx.ID_OK)
    try:
        WindowChromeMixin._close_current_account(window)
    finally:
        undo()
    assert exits == [1] and panel.calls == ["cancel", "preview", "temp"]
