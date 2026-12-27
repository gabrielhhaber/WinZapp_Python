"""What closing the window does: close_action, and the old background_on_close."""
import pytest

from app_settings import _DEFAULTS
from main_window.close_action import CLOSE_ACTIONS, close_decision, resolve_close_action


def test_nothing_chosen_means_background():
    assert _DEFAULTS["close_action"] == ""
    assert resolve_close_action({}) == "background"
    assert resolve_close_action({"close_action": ""}) == "background"


@pytest.mark.parametrize("old, expected", [(True, "background"), (False, "exit")])
def test_the_old_setting_decides_until_a_choice_is_made(old, expected):
    assert resolve_close_action({"background_on_close": old}) == expected


@pytest.mark.parametrize("action", CLOSE_ACTIONS)
def test_a_stored_choice_wins_over_the_old_setting(action):
    assert resolve_close_action({"close_action": action, "background_on_close": False}) == action


def test_an_unknown_stored_value_falls_back_to_the_old_setting():
    assert resolve_close_action({"close_action": "x", "background_on_close": False}) == "exit"


@pytest.mark.parametrize("action, expected", [
    ("background", "hide"), ("exit", "exit"), ("ask", "ask")])
def test_decision_with_a_tray_icon(action, expected):
    assert close_decision(action, True) == expected


@pytest.mark.parametrize("action", CLOSE_ACTIONS)
def test_without_a_tray_icon_closing_exits(action):
    assert close_decision(action, False) == "exit"


class _Event:
    def __init__(self, can_veto=True):
        self.vetoed = False
        self._can_veto = can_veto

    def CanVeto(self):
        return self._can_veto

    def Veto(self):
        self.vetoed = True


class _Window:
    def __init__(self, action, tray=True):
        self.settings = {"general": {"close_action": action}}
        self.tray_icon = object() if tray else None
        self.exited = False
        self.locked = False
        self._window_hidden = False

    def _remember_focus_before_hide(self):
        pass

    def lock_chat_vault(self, **kwargs):
        self.locked = True

    def real_exit(self):
        self.exited = True


def _close(monkeypatch, window, answer, event):
    from main_window import window_lifecycle as wl
    monkeypatch.setattr(wl, "stop_typing_sound", lambda w: None)
    monkeypatch.setattr(wl, "ask_close_action", lambda w: answer)
    wl.WindowLifecycleMixin._on_close(window, event)


def test_cancelling_the_question_keeps_the_window_untouched(monkeypatch):
    window, event = _Window("ask"), _Event()
    _close(monkeypatch, window, "cancel", event)
    assert event.vetoed and not window.exited and not window.locked


def test_choosing_exit_in_the_question_exits(monkeypatch):
    window, event = _Window("ask"), _Event()
    _close(monkeypatch, window, "exit", event)
    assert window.exited and not event.vetoed


def test_an_unvetoable_close_never_asks(monkeypatch):
    window, event = _Window("ask"), _Event(can_veto=False)
    _close(monkeypatch, window, "cancel", event)
    assert window.exited
