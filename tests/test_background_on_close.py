"""Closing the window hides to the tray only while background_on_close is on."""
import pytest

from app_settings import _DEFAULTS
from main_window.window_lifecycle import should_hide_on_close


def test_default_is_on():
    assert _DEFAULTS["background_on_close"] is True
    assert should_hide_on_close({}, True) is True


@pytest.mark.parametrize("setting, tray, expected", [
    (True, True, True),
    (False, True, False),
    (True, False, False),
    (False, False, False),
])
def test_hides_only_with_tray_and_setting(setting, tray, expected):
    assert should_hide_on_close({"background_on_close": setting}, tray) is expected
