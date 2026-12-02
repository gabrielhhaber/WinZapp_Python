"""The consent window's confirm button says what is sent: text for a summary or a
text-only window (writing help, translation), media for a picture, video, voice or PDF."""
import pytest

from ui.dialogs.ai_result_dialog import send_button_key


@pytest.mark.parametrize("kind", ["image", "sticker", "video", "audio", "pdf"])
def test_a_media_window_says_media(kind):
    assert send_button_key(kind) == "ai_send_media"


def test_a_summary_says_text():
    assert send_button_key("text") == "ai_summary_send"


def test_a_text_only_window_without_a_kind_says_text():
    """Writing help and translation open the consent with no media kind."""
    assert send_button_key("") == "ai_summary_send"


@pytest.mark.parametrize("kind", ["image", "video"])
def test_a_media_window_with_its_own_message_still_says_media(kind):
    """The full-video consent passes its own text but sends pictures: it must not say "text"."""
    assert send_button_key(kind) == "ai_send_media"
