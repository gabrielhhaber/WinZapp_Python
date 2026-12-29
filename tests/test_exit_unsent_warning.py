"""Quitting while messages still wait in the send queue asks first.

The queue lives in memory only: a message that has not gone out when WinZapp
exits is lost. A person who asked to exit is told, with the default (and
Escape) keeping WinZapp open. Hiding to the tray, the system ending the
session and WinZapp's own quits never ask. No window opens here:
wx.MessageDialog and the dialog with the "don't show again" box are replaced.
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
    #: the "don't show again" box, as the person leaves it; None: no such box
    box = None
    tick = False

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
        self.settings, self.saved = {"user_interface": {}}, 0

    def save_settings(self):
        self.saved += 1

    def IsShown(self):
        return True  # tray hiding uses SW_HIDE, which wx does not see

    def output(self, text, interrupt=False):
        self.spoken.append((text, interrupt))


@pytest.fixture(autouse=True)
def voices(monkeypatch):
    """No voice message being prepared, whatever other tests left behind."""
    from core.ordered_dispatch import OrderedDispatcher
    dispatcher = OrderedDispatcher()
    monkeypatch.setattr(close_action, "voice_dispatcher", dispatcher)
    return dispatcher


@pytest.fixture
def dialogs(monkeypatch):
    _Dialog.created = []
    monkeypatch.setattr(close_action.wx, "MessageDialog", _Dialog)
    monkeypatch.setattr(close_action, "confirm_with_checkbox", _with_checkbox)
    return _Dialog


def _with_checkbox(parent, message, title, checkbox_label, *, yes_label, no_label,
                   checked, default_yes, announce):
    """confirm_with_checkbox() (it has its own tests) on the same fake dialog."""
    assert checked is False and default_yes is False
    dialog = _Dialog(parent, message, title, wx.CANCEL_DEFAULT)
    dialog.SetOKCancelLabels(yes_label, no_label)
    dialog.box, dialog.announce = checkbox_label, announce
    try:
        return dialog.ShowModal() == wx.ID_OK, dialog.tick
    finally:
        dialog.Destroy()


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
            if name == "global_dir":
                return None         # no other account to ask
            raise AssertionError(f"touched {name} after a declined exit")

    monkeypatch.setattr(wc, "confirm_exit_with_unsent", lambda w: False)
    wc.WindowChromeMixin.quit_all_accounts(_Window())


def _closing_account(others=(), **fields):
    window = types.SimpleNamespace(
        global_dir="G", account_id="me", account_name="Me", registry=None,
        i18n=types.SimpleNamespace(t=lambda key: key), did=[],
        _other_running_account_ids=lambda: list(others),
        _closing_ends_every_account=lambda: False, **fields)
    window.registry = types.SimpleNamespace(list=lambda: [{"id": "me"}, {"id": "other"}])
    window.real_exit = lambda: window.did.append("exit")
    window.Hide = lambda: window.did.append("hide")
    window.output = lambda *a, **k: None
    return window


@pytest.mark.parametrize("others", [(), ("other",)])
def test_closing_the_current_account_stops_when_declined(monkeypatch, others):
    from main_window import window_chrome as wc
    monkeypatch.setattr(wc, "confirm_exit_with_unsent", lambda w: False)
    monkeypatch.setattr(wc.wx, "MessageBox", lambda *a, **k: wc.wx.YES)
    window = _closing_account(others)
    wc.WindowChromeMixin._close_current_account(window)
    assert window.did == []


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
    def __init__(self, recording=False, starting=False, paused=False, system=False, mixed=False):
        self._is_recording = recording
        self._recording_starting = starting
        self._recording_paused = paused
        self._recording_system_audio = mixed
        self._recording_open_token = 0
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
                                  dict(starting=True), dict(system=True), dict(mixed=True)])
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


def test_a_hidden_window_can_announce_the_question(dialogs):
    window = _recording_window(_Panel(recording=True), _window_hidden=True)
    assert confirm_exit_with_unsent(window) is False
    dialogs.created[0].announce()       # called by the dialog, only when hidden
    assert window.spoken == [("exit_recording_message", True)]


@pytest.mark.parametrize("answer, tick, still_asks", [
    (wx.ID_OK, True, False), (wx.ID_OK, False, True),
    (wx.ID_CANCEL, True, True)])        # the box counts only together with the exit
def test_dont_show_again_turns_the_setting_off(dialogs, monkeypatch, answer, tick, still_asks):
    window = _recording_window(_Panel(recording=True))
    monkeypatch.setattr(_Dialog, "tick", tick)
    _show(monkeypatch, lambda: answer)
    assert confirm_exit_with_unsent(window) is (answer == wx.ID_OK)
    assert dialogs.created[0].box == "mark_all_read_dont_show_again"
    assert window.settings["user_interface"].get("confirm_exit_recording", True) is still_asks
    assert window.saved == (0 if still_asks else 1)


def test_with_the_setting_off_the_recording_is_discarded_without_a_question(dialogs):
    panel = _Panel(recording=True)
    window = _recording_window(panel)
    window.settings["user_interface"]["confirm_exit_recording"] = False
    assert confirm_exit_with_unsent(window) is True
    assert dialogs.created == [] and panel.calls == ["cancel", "preview", "temp"]


def test_the_unsent_messages_are_asked_about_whatever_the_setting(dialogs):
    window = _recording_window(_Panel(recording=True), unsent=1)
    window.settings["user_interface"]["confirm_exit_recording"] = False
    assert confirm_exit_with_unsent(window) is False
    assert [(d.message, d.box) for d in dialogs.created] == [("exit_unsent_message", None)]


def test_discarding_never_sends(dialogs):
    panel = _Panel(recording=True)

    def _sent(*a):
        raise AssertionError("a discarded recording was sent")
    panel._send_voice_message = panel._on_send_voice_status = _sent
    undo = _answer(wx.ID_OK)
    try:
        assert confirm_exit_with_unsent(_recording_window(panel)) is True
    finally:
        undo()
    assert panel.calls == ["cancel", "preview", "temp"]


@pytest.mark.parametrize("name", ["conversations_panel", "archived_conversations_panel",
                                  "locked_conversations_panel", "status_panel"])
def test_every_panel_that_records_is_asked_about_and_holds_background_work(dialogs, name):
    from main_window.calls import CallsMixin
    window = _Window(0)
    assert CallsMixin._audio_capture_in_progress(window) is False
    setattr(window, name, _Panel(recording=True))
    assert CallsMixin._audio_capture_in_progress(window) is True
    assert confirm_exit_with_unsent(window) is False        # the default answer
    assert [d.message for d in dialogs.created] == ["exit_recording_message"]


def _show(monkeypatch, *steps):
    """Each dialog runs the next step while it is open, then answers with it."""
    steps = list(steps)

    def show(self):
        return steps.pop(0)() or wx.ID_OK
    monkeypatch.setattr(_Dialog, "ShowModal", show)
    return steps


def _start(panel):
    panel._is_recording = True
    panel._recording_open_token += 1


@pytest.mark.parametrize("second, answer", [(lambda: None, True), (lambda: wx.ID_CANCEL, False)])
def test_a_recording_started_during_the_unsent_question_is_asked_about(dialogs, monkeypatch, second, answer):
    panel = _Panel()
    _show(monkeypatch, lambda: _start(panel), second)
    assert confirm_exit_with_unsent(_recording_window(panel, unsent=1)) is answer
    assert [d.message for d in dialogs.created] == ["exit_unsent_message", "exit_recording_message"]
    assert panel.calls == (["cancel", "preview", "temp"] if answer else [])


def test_another_recording_in_the_same_panel_is_a_new_question(dialogs, monkeypatch):
    panel = _Panel(recording=True)
    _show(monkeypatch, lambda: _start(panel), lambda: wx.ID_CANCEL)
    assert confirm_exit_with_unsent(_recording_window(panel)) is False
    assert len(dialogs.created) == 2 and panel.calls == []


def test_a_recording_that_ended_during_the_question_is_not_cancelled(dialogs, monkeypatch):
    panel = _Panel(recording=True)
    _show(monkeypatch, lambda: setattr(panel, "_is_recording", False))
    assert confirm_exit_with_unsent(_recording_window(panel)) is True
    assert panel.calls == []


def test_a_recording_sent_during_its_question_is_then_an_unsent_message(dialogs, monkeypatch, voices):
    """Sent, but still being prepared: it is in no queue yet and would be lost."""
    panel = _Panel(recording=True)

    def _send():
        panel._is_recording = False
        voices.reserve("chat")
    _show(monkeypatch, _send, lambda: wx.ID_CANCEL)
    assert confirm_exit_with_unsent(_recording_window(panel)) is False
    assert [d.message for d in dialogs.created] == ["exit_recording_message", "exit_unsent_message"]


def test_voice_messages_being_prepared_add_to_the_count(voices):
    voices.reserve("chat")
    assert close_action.messages_that_would_be_lost(_Window(2)) == 3


def test_a_second_exit_repeats_the_open_question_instead_of_stacking(dialogs, monkeypatch):
    panel = _Panel(recording=True)
    window = _recording_window(panel)
    nested, raised = [], []
    monkeypatch.setattr(close_action, "bring_open_question_to_front", raised.append)
    _show(monkeypatch, lambda: nested.append(confirm_exit_with_unsent(window)) or wx.ID_CANCEL,
          lambda: wx.ID_CANCEL)
    assert confirm_exit_with_unsent(window) is False
    assert nested == [False] and len(dialogs.created) == 1
    assert window.spoken == [("exit_recording_message", True)]
    assert raised == [window]                               # speech alone may be muted
    assert confirm_exit_with_unsent(window) is False        # answered: it asks again
    assert len(dialogs.created) == 2


def test_the_open_question_is_raised_whichever_kind_it_is(monkeypatch):
    from core import dialog_foreground as df
    raised = []
    monkeypatch.setattr(df, "force_foreground", lambda hwnd, **k: raised.append(hwnd) or True)
    window = types.SimpleNamespace(GetHandle=lambda: 1)
    ours = types.SimpleNamespace(IsModal=lambda: True, IsShown=lambda: True,
                                 Raise=lambda: None, GetHandle=lambda: 2)
    monkeypatch.setattr(df.wx, "GetTopLevelWindows", lambda: [ours], raising=False)
    monkeypatch.setattr(df, "_last_active_popup", lambda hwnd: 3)
    # Settings (ours) lies under the native question: the question is raised.
    assert df.bring_open_question_to_front(window) and raised == [3]
    monkeypatch.setattr(df, "_last_active_popup", lambda hwnd: hwnd)        # Windows knows none
    assert df.bring_open_question_to_front(window) and raised == [3, 2]
    monkeypatch.setattr(df.wx, "GetTopLevelWindows", lambda: [], raising=False)     # none open
    assert not df.bring_open_question_to_front(window) and raised == [3, 2]


def test_a_question_that_failed_can_be_asked_again(dialogs, monkeypatch):
    def _boom():
        raise RuntimeError("dialog failed")
    window = _recording_window(_Panel(recording=True))
    _show(monkeypatch, _boom, lambda: None)
    with pytest.raises(RuntimeError):
        confirm_exit_with_unsent(window)
    assert confirm_exit_with_unsent(window) is True


def test_closing_this_account_while_another_runs_discards_the_recording(monkeypatch, dialogs):
    from main_window import window_chrome as wc
    panel = _Panel(recording=True)
    window = _closing_account(["other"], conversations_panel=panel, message_queue=None,
                              IsShown=lambda: True, _window_hidden=False)
    from main_window import window_lifecycle
    monkeypatch.setattr(window_lifecycle, "_arm_hard_exit", lambda *a, **k: None)   # never a real timer
    monkeypatch.setattr(wc.threading, "Thread",
                        lambda **k: types.SimpleNamespace(start=lambda: window.did.append("hand over")))
    _show(monkeypatch, lambda: wx.ID_CANCEL, lambda: wx.ID_OK)
    wc.WindowChromeMixin._close_current_account(window)
    assert window.did == [] and panel.calls == []
    wc.WindowChromeMixin._close_current_account(window)
    assert window.did == ["hide", "hand over"] and panel.calls == ["cancel", "preview", "temp"]


def test_an_account_that_closed_during_the_question_is_not_started_again(monkeypatch):
    from main_window import window_chrome as wc
    running = ["other"]
    window = _closing_account()
    window._other_running_account_ids = lambda: list(running)
    monkeypatch.setattr(wc, "confirm_exit_with_unsent", lambda w: running.clear() or True)
    wc.WindowChromeMixin._close_current_account(window)
    assert window.did == ["exit"]


def test_closing_the_last_account_then_saying_no_keeps_the_recording(monkeypatch, dialogs):
    from main_window.window_chrome import WindowChromeMixin
    import main_window.window_chrome as chrome
    panel = _Panel(recording=True)
    window = _recording_window(panel)
    window.global_dir, window.account_id = "g", "a"
    window.registry = None
    window._other_running_account_ids = lambda: []
    window._closing_ends_every_account = lambda: False
    window.real_exit = lambda: exits.append(1)
    exits = []
    monkeypatch.setattr(chrome.wx, "MessageBox", lambda *a, **k: chrome.wx.NO)
    WindowChromeMixin._close_current_account(window)
    assert dialogs.created == [] and exits == [] and panel.calls == [] and panel._is_recording
    monkeypatch.setattr(chrome.wx, "MessageBox", lambda *a, **k: chrome.wx.YES)
    undo = _answer(wx.ID_OK)
    try:
        WindowChromeMixin._close_current_account(window)
    finally:
        undo()
    assert exits == [1] and panel.calls == ["cancel", "preview", "temp"]
