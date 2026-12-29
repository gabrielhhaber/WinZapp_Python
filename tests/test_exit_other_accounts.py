"""Exit ends every account: one of the others recording a voice message is asked
about first (main_window/exit_other_accounts.py). The accounts and the dialogs
are stubs; the worker thread is the real one, driven by hand."""

import threading
from types import SimpleNamespace

import pytest

import ipc
from main_window import close_action, exit_other_accounts, window_chrome
from main_window.exit_other_accounts import ask_about_other_accounts


class _Window(window_chrome.WindowChromeMixin):
    def __init__(self, others=("b", "c")):
        self.global_dir, self.account_id = "gd", "me"
        self.others = list(others)
        self.i18n = SimpleNamespace(t=lambda key: {
            "exit_other_recording_message": "recording in {accounts}",
            "acc_default_name": "Main account"}.get(key, key))
        self.registry = SimpleNamespace(list=lambda: [
            {"id": "me", "name": "Me"}, {"id": "b", "name": "default"}, {"id": "c", "name": "Work"}])
        self.settings, self.saved, self.spoken = {"user_interface": {}}, 0, []

    def _other_running_account_ids(self, lock_timeout=None):
        self.lock_timeout = lock_timeout
        return list(self.others)

    def output(self, text, interrupt=False):
        self.spoken.append(text)

    def save_settings(self):
        self.saved += 1


class _Desk:
    """What the accounts answer, what is asked, and the calls left for the GUI
    thread."""

    def __init__(self):
        self.recording, self.queries, self.questions = set(), [], []
        self.answers = []               # (confirmed, box ticked), one per question
        self.pending, self.arrived = [], threading.Semaphore(0)

    def call_after(self, fn, *args):
        self.pending.append((fn, args))
        self.arrived.release()

    def run(self):
        """The GUI thread takes the next answer."""
        assert self.arrived.acquire(timeout=5)
        fn, args = self.pending.pop(0)
        fn(*args)

    def confirm(self, window, message, title, box, *, yes_label, no_label, checked,
                default_yes, announce):
        assert not checked and not default_yes
        assert (title, box, yes_label, no_label) == (
            "exit_recording_title", "mark_all_read_dont_show_again",
            "exit_recording_discard", "cancel")
        self.questions.append(message)
        answer = self.answers.pop(0)
        return answer() if callable(answer) else answer


@pytest.fixture
def desk(monkeypatch):
    desk = _Desk()

    def query(gd, other, timeout=None):
        desk.queries.append((other, threading.current_thread().name))
        return other in desk.recording
    monkeypatch.setattr(ipc, "request_recording", query)
    monkeypatch.setattr(exit_other_accounts.wx, "CallAfter", desk.call_after)
    monkeypatch.setattr(close_action, "confirm_with_checkbox", desk.confirm)
    monkeypatch.setattr(close_action, "bring_open_question_to_front", lambda window: None)
    return desk


@pytest.fixture
def went_on():
    calls = []
    return SimpleNamespace(calls=calls, go=lambda: calls.append(1))


def test_nobody_recording_goes_on_without_a_question(desk, went_on):
    window = _Window()
    assert ask_about_other_accounts(window, went_on.go) is True
    assert went_on.calls == []              # the accounts are asked off the GUI thread
    desk.run()
    assert went_on.calls == [1] and desk.questions == []
    assert sorted(other for other, _ in desk.queries) == ["b", "c"]
    assert all(name.startswith("exit-ask-recording") for _, name in desk.queries)


def test_the_accounts_recording_are_named_in_one_question(desk, went_on):
    desk.recording, desk.answers = {"b", "c"}, [(True, False)]
    ask_about_other_accounts(_Window(), went_on.go)
    desk.run()
    assert desk.questions == ["recording in Main account, Work"] and went_on.calls == []
    desk.run()                              # asked again: nothing new
    assert went_on.calls == [1] and len(desk.questions) == 1


def test_cancel_keeps_everything_open(desk, went_on):
    window = _Window()
    desk.recording, desk.answers = {"c"}, [(False, True)]
    ask_about_other_accounts(window, went_on.go)
    desk.run()
    assert went_on.calls == [] and desk.pending == []
    assert window.settings == {"user_interface": {}} and window.saved == 0
    assert window._exit_question_open is None and not window._exit_lookup_running


def test_dont_show_again_turns_the_setting_off_and_nobody_is_asked_after(desk, went_on):
    window = _Window()
    desk.recording, desk.answers = {"c"}, [(True, True)]
    ask_about_other_accounts(window, went_on.go)
    desk.run()
    assert went_on.calls == [1]
    assert window.settings["user_interface"] == {"confirm_exit_other_recording": False}
    assert window.saved == 1
    assert ask_about_other_accounts(window, went_on.go) is False    # the caller goes on itself


def test_an_account_that_starts_recording_during_the_question_is_asked_about(desk, went_on):
    desk.recording = {"c"}
    desk.answers = [lambda: desk.recording.add("b") or (True, False), (True, False)]
    ask_about_other_accounts(_Window(), went_on.go)
    desk.run()
    desk.run()
    assert desk.questions == ["recording in Work", "recording in Main account"]
    desk.run()
    assert went_on.calls == [1]


def test_a_second_exit_starts_nothing(desk, went_on):
    window = _Window()
    desk.recording = {"c"}
    assert ask_about_other_accounts(window, went_on.go) is True
    assert ask_about_other_accounts(window, went_on.go) is True     # still being asked
    nested = []
    desk.answers = [lambda: nested.append(ask_about_other_accounts(window, went_on.go)) or (False, False)]
    desk.run()
    assert nested == [True] and window.spoken == ["recording in Work"]
    assert desk.pending == [] and went_on.calls == [] and len(desk.questions) == 1


@pytest.mark.parametrize("flag", ["_exit_requested", "_shutting_down"])
def test_an_end_decided_meanwhile_is_not_asked_about(desk, went_on, flag):
    window = _Window()
    desk.recording = {"c"}
    ask_about_other_accounts(window, went_on.go)
    setattr(window, flag, True)
    desk.run()
    assert went_on.calls == [] and desk.questions == []


def test_accounts_that_cannot_be_asked_never_hold_the_exit(desk, went_on, monkeypatch):
    window = _Window()
    window._other_running_account_ids = lambda **k: 1 / 0
    ask_about_other_accounts(window, went_on.go)
    desk.run()
    assert went_on.calls == [1] and desk.questions == []


@pytest.mark.parametrize("field", ["global_dir", "account_id"])
def test_a_window_without_accounts_goes_on_by_itself(desk, went_on, field):
    window = _Window()
    setattr(window, field, None)
    assert ask_about_other_accounts(window, went_on.go) is False
    assert desk.queries == [] and went_on.calls == []


def test_the_exit_menu_asks_the_other_accounts_before_its_own_question(desk, monkeypatch):
    """The own question comes last: a yes there already discards the recording."""
    window = _Window()
    own = []
    monkeypatch.setattr(window_chrome, "confirm_exit_with_unsent", lambda w: own.append(1) and False)
    desk.recording, desk.answers = {"c"}, [(False, False), (True, False)]
    window.quit_all_accounts()
    desk.run()
    assert own == [] and len(desk.questions) == 1       # kept open
    window.quit_all_accounts()
    desk.run()
    assert own == []
    desk.run()
    assert own == [1] and len(desk.questions) == 2      # and only once more


def test_the_list_of_accounts_is_not_waited_for_long(desk, went_on):
    """A frozen process can hold the leases' lock for its usual 30 seconds."""
    window = _Window()
    ask_about_other_accounts(window, went_on.go)
    desk.run()
    assert window.lock_timeout == exit_other_accounts.LEASE_SECONDS <= 2


def _closing(monkeypatch, window):
    own = []
    monkeypatch.setattr(window_chrome, "confirm_exit_with_unsent", lambda w: own.append(1) and False)
    return own


def test_closing_only_this_account_asks_the_others_nothing(desk, monkeypatch):
    window = _Window()
    own = _closing(monkeypatch, window)
    desk.recording = {"c"}
    window._close_current_account()
    assert own == [1] and desk.queries == [] and desk.questions == []


def test_closing_an_account_that_ends_the_others_asks_about_them_first(desk, monkeypatch):
    """The Mac with an update waiting to install (sparkle_mac.py)."""
    window = _Window()
    window._closing_ends_every_account = lambda: True
    own = _closing(monkeypatch, window)
    desk.recording, desk.answers = {"c"}, [(False, False), (True, False)]
    window._close_current_account()
    desk.run()
    assert own == [] and len(desk.questions) == 1       # kept open
    window._close_current_account()
    desk.run()
    desk.run()
    assert own == [1] and len(desk.questions) == 2


def test_an_exit_already_decided_asks_nobody(desk, monkeypatch):
    from main_window import window_lifecycle
    window = _Window()
    window.Hide = lambda: None
    monkeypatch.setattr(window_lifecycle, "_arm_hard_exit", lambda *a, **k: None)
    monkeypatch.setattr(window_chrome, "silence_for_exit", lambda w: None)
    monkeypatch.setattr(window_chrome.threading, "Thread",
                        lambda **k: SimpleNamespace(start=lambda: None))
    window.quit_all_accounts(confirmed=True)
    assert desk.queries == [] and desk.questions == []
