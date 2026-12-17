"""core/tray_restore_focus.py: the global shortcut's restore-focus setting."""
from core import tray_restore_focus as trf


def test_unknown_values_fall_back_to_the_default():
    assert trf.normalize("nonsense") == trf.LAST_FOCUSED
    assert trf.normalize(None) == trf.LAST_FOCUSED
    assert trf.normalize("chat_list") == trf.CHAT_LIST


def test_only_the_global_shortcut_reads_the_setting():
    settings = {"user_interface": {"tray_restore_focus": "chat_list"}}
    assert trf.wants_chat_list(settings, True)
    assert not trf.wants_last_focused(settings, True)
    assert not trf.wants_chat_list(settings, False)
    assert not trf.wants_last_focused(settings, False)


def test_default_is_the_last_focused_control():
    assert trf.wants_last_focused({}, True)
    assert trf.wants_last_focused(None, True)
