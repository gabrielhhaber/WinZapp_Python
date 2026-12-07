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
