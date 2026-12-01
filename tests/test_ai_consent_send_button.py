"""The consent window's confirm button says what is sent: text for a summary or a
text-only window (writing help, translation), media for a picture, video, voice or PDF."""
import pytest

from ui.dialogs.ai_result_dialog import send_button_key


@pytest.mark.parametrize("kind", ["image", "sticker", "video", "audio", "pdf"])
def test_a_media_window_says_media(kind):
    assert send_button_key(kind, text_only_window=False) == "ai_send_media"


def test_a_summary_says_text():
    assert send_button_key("text", text_only_window=False) == "ai_summary_send"


@pytest.mark.parametrize("kind", ["text", "writing", "image"])
def test_a_window_that_names_its_own_destination_says_text(kind):
    """Writing help and translation pass their own message, so they send text whatever kind they carry."""
    assert send_button_key(kind, text_only_window=True) == "ai_summary_send"
