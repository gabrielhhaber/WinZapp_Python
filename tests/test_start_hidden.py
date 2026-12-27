"""Start in the tray: the start_hidden setting (issue 1157)."""
import pytest

from app_settings import _DEFAULTS
from main_window.start_hidden import start_hidden_wanted


def test_off_by_default():
    assert _DEFAULTS["start_hidden"] is False
    assert start_hidden_wanted({}, paired=True) is False


def test_on_with_tray_and_a_paired_account():
    assert start_hidden_wanted({"start_hidden": True}, paired=True) is True


def test_never_without_the_tray_icon():
    assert start_hidden_wanted({"start_hidden": True, "show_tray_icon": False}, paired=True) is False


@pytest.mark.parametrize("paired", [False, None])
def test_never_before_pairing(paired):
    assert start_hidden_wanted({"start_hidden": True}, paired=paired) is False
