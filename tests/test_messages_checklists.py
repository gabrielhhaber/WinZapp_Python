"""The three checklists of Settings > Messages: every switch keeps its settings
key and default (the lists share the functions of audio_playback_checklists)."""

from ui.dialogs import audio_playback_checklists as lists
from ui.dialogs import messages_checklists as messages

ALL = messages.DISPLAY + messages.BEHAVIOR + messages.WINDOWS


def test_the_eleven_switches_keep_their_keys_and_defaults():
    assert {key: default for _, key, default, _ in ALL} == {
        "show_typing_row": False, "show_yesterday_label": True, "show_link_previews": True,
        "forwarded_prefix_enabled": False, "starred_prefix_enabled": False,
        "read_on_arrival_when_focused": False,
        "preserve_typed_text_as_attachment_caption": True,
        "delete_media_from_phone": True, "forward_keep_link_preview": True,
        "conversation_video_media_viewer_dialog": True, "status_media_viewer_dialog": True,
    }
    assert {section for section, *_ in ALL} == {"user_interface"}


def test_nothing_set_shows_the_defaults():
    checked = lists.checked_keys(ALL, {})
    assert "show_link_previews" in checked and "show_typing_row" not in checked


def test_storing_writes_every_switch():
    settings = {}
    lists.apply_checked(messages.DISPLAY, settings, ["show_typing_row"])
    assert settings["user_interface"]["show_typing_row"] is True
    assert settings["user_interface"]["show_yesterday_label"] is False


def test_no_key_is_in_two_lists():
    keys = [key for _, key, _, _ in ALL]
    assert len(keys) == len(set(keys))
