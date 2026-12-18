"""The two checklists of Settings > Audio (voice note playback): which
settings they read and write, with no window."""

import pytest

from ui.dialogs import audio_playback_checklists as ap

ALL = ap.PLAYBACK + ap.HIDDEN


def test_a_missing_setting_takes_the_rows_default():
    checked = ap.checked_keys(ALL, {})
    assert checked == [key for _, key, default, _ in ALL if default]
    assert "mark_audio_played_in_list" in checked
    assert "hide_speed_button" not in checked


def test_a_hidden_control_set_on_is_checked():
    settings = {"audio_playback": {"hide_progress_bar": True}}
    assert ap.checked_keys(ap.HIDDEN, settings) == ["hide_progress_bar"]


def test_apply_writes_each_switch_in_its_own_section():
    settings = {}
    ap.apply_checked(ap.PLAYBACK, settings, ["pause_voice_on_record"])
    assert settings["user_interface"]["pause_voice_on_record"] is True
    assert settings["user_interface"]["auto_play_voice_in_sequence"] is False
    assert settings["audio_playback"]["mark_audio_played_in_list"] is False


@pytest.mark.parametrize("rows", [ap.PLAYBACK, ap.HIDDEN])
def test_storing_what_was_loaded_changes_nothing(rows):
    settings = {"user_interface": {"auto_focus_next_audio": False}}
    before = ap.checked_keys(rows, settings)
    ap.apply_checked(rows, settings, before)
    assert ap.checked_keys(rows, settings) == before


def test_the_keys_do_not_repeat():
    keys = [key for _, key, _, _ in ALL]
    assert len(keys) == len(set(keys))
