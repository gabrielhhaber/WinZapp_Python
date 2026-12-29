"""Installing an update ends every account: what Exit asks is asked first, with
the same settings (client/update_questions.py). Accounts, dialogs and wx are
stubs; no window is created."""

import threading
import types

import pytest

import ipc
import pending_install
import update_questions
import updater
from core.update_handoff import InstallHandoff
from main_window import close_action, exit_other_accounts


class _Panel:
    def __init__(self):
        self._is_recording, self.calls = True, []

    def _cancel_active_recording(self):
        self.calls.append("cancel")
        self._is_recording = False


class _Window:
    def __init__(self, others=("b",), recording_here=False, **settings):
        self.global_dir, self.account_id = "gd", "me"
        self.others = others
        self.i18n = types.SimpleNamespace(t=lambda key: {
            "exit_other_recording_message": "other: {accounts}"}.get(key, key))
        self.registry = types.SimpleNamespace(list=lambda: [{"id": "b", "name": "Work"}])
        self.settings = {"user_interface": settings, "general": {}}
        self.conversations_panel = _Panel() if recording_here else None
        self.message_queue, self.spoken, self.exits = None, [], 0

    def _other_running_account_ids(self, lock_timeout=None):
        return list(self.others)

    def output(self, text, interrupt=False):
        self.spoken.append(text)

    def save_settings(self):
        pass

    def real_exit(self):
        self.exits += 1


@pytest.fixture
def desk(monkeypatch):
    """Questions asked, their answers, and the accounts that are recording."""
    desk = types.SimpleNamespace(recording=set(), questions=[], answers=[], queue=[],
                                 arrived=threading.Semaphore(0))

    def confirm(window, message, title, box, **kw):
        desk.questions.append(message)
        answer = desk.answers.pop(0)
        return answer() if callable(answer) else answer

    def call_after(fn, *args):
        desk.queue.append((fn, args))
        desk.arrived.release()

    def run():
        """The GUI thread takes its next call."""
        assert desk.arrived.acquire(timeout=5)
        fn, args = desk.queue.pop(0)
        fn(*args)
    desk.run = run
    monkeypatch.setattr(ipc, "request_recording", lambda gd, other, timeout=None: other in desk.recording)
    monkeypatch.setattr(close_action, "confirm_with_checkbox", confirm)
    monkeypatch.setattr(close_action, "bring_open_question_to_front", lambda window: None)
    monkeypatch.setattr(close_action, "voice_dispatcher", types.SimpleNamespace(pending_count=lambda: 0))
    monkeypatch.setattr(exit_other_accounts.wx, "CallAfter", call_after)
    return desk


def _ask(window, **kw):
    done = []
    update_questions.ask_before_update(window, done.append, **kw)
    return done


def test_with_nothing_recording_nothing_is_asked(desk):
    done = _ask(_Window())
    assert done == []               # the accounts are asked off the GUI thread
    desk.run()
    assert done == [True] and desk.questions == []


def test_the_other_accounts_come_first_then_this_one_and_nothing_is_discarded(desk):
    window = _Window(recording_here=True)
    desk.recording, desk.answers = {"b"}, [(True, False), (True, False)]
    done = _ask(window)
    desk.run()
    desk.run()
    assert desk.questions == ["other: Work", "exit_recording_message"] and done == [True]
    assert window.conversations_panel.calls == []       # the install can still fail


@pytest.mark.parametrize("others, here, answers", [
    ({"b"}, False, [(False, False)]),
    (set(), True, [(False, False)]),
])
def test_keeping_a_recording_holds_the_install_back(desk, others, here, answers):
    window = _Window(recording_here=here)
    desk.recording, desk.answers = others, answers
    done = _ask(window)
    desk.run()
    assert done == [False] and len(desk.questions) == 1


def test_it_follows_the_settings_of_exit(desk):
    window = _Window(recording_here=True, confirm_exit_recording=False,
                     confirm_exit_other_recording=False)
    desk.recording = {"b"}
    assert _ask(window) == [True] and desk.questions == []


def test_an_update_given_up_while_the_accounts_answer_asks_nothing(desk):
    wanted = [True]
    desk.recording = {"b"}
    done = _ask(_Window(recording_here=True), wanted=lambda: wanted[0])
    wanted[0] = False
    desk.run()
    assert done == [False] and desk.questions == []


def test_with_an_exit_question_already_open_the_install_waits(desk):
    window = _Window()
    window._exit_question_open = "leave?"
    assert _ask(window) == [False] and window.spoken == ["leave?"]


@pytest.mark.parametrize("flag", ["_exit_requested", "_shutting_down"])
def test_an_app_already_closing_asks_nothing(desk, flag):
    window = _Window(recording_here=True, confirm_exit_other_recording=False)
    setattr(window, flag, True)
    assert _ask(window) == [False] and desk.questions == []


def test_a_question_about_this_account_that_fails_answers_once_and_raises_nothing(desk):
    window = _Window(recording_here=True, confirm_exit_other_recording=False)
    desk.answers = [lambda: 1 / 0]
    assert _ask(window) == [False]


def test_a_question_that_fails_still_answers(desk):
    window = _Window()
    desk.recording, desk.answers = {"b"}, [lambda: 1 / 0]
    done = _ask(window)
    with pytest.raises(ZeroDivisionError):
        desk.run()
    assert done == [False]


# -- the worker's side ---------------------------------------------------------

def _dialog(window, relaunch=True):
    focused = []
    return types.SimpleNamespace(
        _main_window=window, _relaunch_app=relaunch, _handoff=InstallHandoff(), focused=focused,
        _cancel_btn=types.SimpleNamespace(SetFocus=lambda: focused.append(1)))


def _worker(dialog):
    result = []
    thread = threading.Thread(target=lambda: result.append(update_questions.may_end_accounts(dialog)),
                              daemon=True)
    thread.start()
    return thread, result


@pytest.mark.parametrize("answer", [True, False])
def test_the_worker_waits_for_the_answer(desk, answer):
    desk.recording, desk.answers = {"b"}, [(answer, False)]
    dialog = _dialog(_Window())
    thread, result = _worker(dialog)
    desk.run()              # asks the accounts
    desk.run()              # asks the person
    if answer:
        desk.run()          # nobody else started meanwhile
    thread.join(5)
    assert result == [answer] and dialog.focused == ([1] if answer else [])


def test_an_install_on_exit_is_not_asked_about_again(desk):
    dialog = _dialog(_Window(recording_here=True), relaunch=False)
    assert update_questions.may_end_accounts(dialog) is True
    assert desk.queue == [] and desk.questions == []


def test_a_failure_to_ask_never_leaves_the_worker_waiting(desk, monkeypatch):
    monkeypatch.setattr(update_questions, "ask_before_update", lambda *a, **k: 1 / 0)
    thread, result = _worker(_dialog(_Window()))
    desk.run()
    thread.join(5)
    assert result == [False]


# -- what becomes of the package ------------------------------------------------

class _Checker(updater.UpdateChecker):
    def __init__(self, window):
        self._mw, self.retries, self.releases = window, 0, 0
        window._update_checker = self

    def _schedule_retry(self, interval=None):
        self.retries += 1

    def _release_prompt(self):
        self.releases += 1


def _progress(monkeypatch, *, kept="", ok=False):
    prog = types.SimpleNamespace(_install_ok=ok, _error_msg="", _kept_package=kept,
                                 run=lambda: updater.wx.ID_OK if ok else updater.wx.ID_CANCEL,
                                 Destroy=lambda: None)
    monkeypatch.setattr(updater, "UpdateProgressDialog", lambda *a, **k: prog)
    monkeypatch.setattr(updater, "bring_to_front_if_hidden", lambda *a, **k: None)
    discarded = []
    monkeypatch.setattr(updater, "discard_package", discarded.append)
    monkeypatch.setattr(pending_install, "refresh_menu", lambda mw: None)
    return discarded


ARGS = ("9.9.9", "zip", "sums", "sig", False)


@pytest.mark.parametrize("on_exit, slot", [(False, "_pending_install"), (True, "_staged_update")])
def test_the_declined_package_waits_and_the_prompt_stays_held(desk, monkeypatch, on_exit, slot):
    window = _Window()
    window.settings["general"]["update_on_exit"] = on_exit
    checker = _Checker(window)
    discarded = _progress(monkeypatch, kept="dir")
    checker._do_install(*ARGS)
    assert getattr(checker, slot) == (ARGS, "dir") and checker._background_version == "9.9.9"
    assert discarded == [] and checker.releases == 0 and window.exits == 0
    assert not checker._install_pending and window.spoken == ["update_install_later_said"]
    assert pending_install.has_pending(window)


def test_a_package_kept_while_the_app_closes_is_not_announced(desk, monkeypatch):
    window = _Window()
    window._exit_requested = True
    _progress(monkeypatch, kept="dir")
    _Checker(window)._do_install(*ARGS)
    assert window.spoken == []


@pytest.mark.parametrize("start, slot", [
    ("install_pending_update", "_pending_install"), ("install_staged_now", "_staged_update")])
def test_installing_it_again_from_help_and_declining_keeps_it(desk, monkeypatch, start, slot):
    window = _Window()
    window.settings["general"]["update_on_exit"] = slot == "_staged_update"
    checker = _Checker(window)
    setattr(checker, slot, (ARGS, "dir"))
    _progress(monkeypatch, kept="dir")
    assert getattr(checker, start)() is True
    assert getattr(checker, slot) == (ARGS, "dir") and checker._background_version == "9.9.9"
    _progress(monkeypatch)                      # cancelled for good: nothing waits
    getattr(checker, start)()
    assert not pending_install.has_pending(window) and checker._background_version == ""


def test_the_recording_is_discarded_only_when_the_installer_runs(desk, monkeypatch):
    window = _Window(recording_here=True)
    checker = _Checker(window)
    _progress(monkeypatch)
    checker._do_install(*ARGS)
    assert window.conversations_panel.calls == [] and window.exits == 0
    _progress(monkeypatch, ok=True)
    checker._do_install(*ARGS)
    assert window.conversations_panel.calls == ["cancel"] and window.exits == 1


@pytest.mark.parametrize("panel", ["archived_conversations_panel", "status_panel"])
def test_a_recording_in_any_panel_puts_off_a_background_install(panel):
    from update_background import may_interrupt_now
    window = _Window()
    assert may_interrupt_now(window)
    setattr(window, panel, _Panel())
    assert not may_interrupt_now(window)
