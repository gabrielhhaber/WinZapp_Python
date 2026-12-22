"""The two checklists of Settings > Accessibility > Spoken content: which
settings they read and write (the pure part, without a window)."""

import pytest

from ui.dialogs import spoken_content_checklists as sc

ALL = sc.ANNOUNCE + sc.SPEAK


def test_a_missing_switch_is_on():
    assert sc.checked_keys(ALL, {}) == [key for _, key, _ in ALL]


def test_a_switch_turned_off_is_not_checked():
    settings = {"speech_content": {"announce_pinned_messages": False},
                "general": {"announce_sync_events": False}}
    checked = sc.checked_keys(ALL, settings)
    assert "announce_pinned_messages" not in checked
    assert "announce_sync_events" not in checked
    assert "announce_recording" in checked


def test_apply_writes_every_switch_in_its_own_section():
    settings = {}
    sc.apply_checked(sc.ANNOUNCE, settings, ["announce_recording"])
    assert settings["speech_content"]["announce_recording"] is True
    assert settings["speech_content"]["announce_media_progress"] is False
    assert settings["general"]["announce_sync_events"] is False


@pytest.mark.parametrize("rows", [sc.ANNOUNCE, sc.SPEAK])
def test_loading_what_was_stored_changes_nothing(rows):
    settings = {"speech_content": {rows[0][1]: False}}
    sc.apply_checked(rows, settings, sc.checked_keys(rows, settings))
    assert settings["speech_content"][rows[0][1]] is False


def test_the_keys_do_not_repeat():
    keys = [key for _, key, _ in ALL]
    assert len(keys) == len(set(keys))


def test_a_row_has_no_alt_letter():
    class I18n:
        def t(self, key):
            return "Announce &media"
    assert sc.row_label(I18n(), "x") == "Announce media"


def test_the_typing_announcement_is_the_first_row_of_the_announce_list():
    assert sc.ANNOUNCE[0] == ("speech_content", "announce_typing", "speech_announce_typing_label")


def test_the_typing_row_is_written_with_the_other_announcements():
    settings = {"speech_content": {"announce_typing": True}}
    checked = [key for _section, key, _ in sc.ANNOUNCE if key != "announce_typing"]
    sc.apply_checked(sc.ANNOUNCE, settings, checked)
    assert settings["speech_content"]["announce_typing"] is False
    assert sc.checked_keys(sc.ANNOUNCE, settings)[0:1] != ["announce_typing"]
