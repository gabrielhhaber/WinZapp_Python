"""core/message_ids.py: the bare id inside a serialized WhatsApp id, and every
place that used to work it out on its own."""

import pytest

from core import media_on_disk, message_edit, send_contract, utils
from core.message_ids import bare_id
from core.transcription import message_audio
from ui.conversation_panel import media_paths

CASES = [
    ("3EB0ABC", "3EB0ABC"),
    ("false_5511999990000@c.us_3EB0ABC", "3EB0ABC"),
    ("true_123-456@g.us_3EB0ABC_5511999990000@c.us", "3EB0ABC"),
    ("false_3EB0ABC", "3EB0ABC"),
    ("", ""),
]


@pytest.mark.parametrize("raw, expected", CASES)
def test_the_third_part_or_the_last(raw, expected):
    assert bare_id(raw) == expected


@pytest.mark.parametrize("raw, expected", CASES)
def test_every_entry_point_gives_the_same_id(raw, expected):
    assert media_on_disk.stored_id(raw) == expected
    assert message_edit.clean_message_id(raw) == expected
    assert message_audio.clean_message_id(raw) == expected
    assert media_paths.media_cache_id(raw) == expected
    assert utils.media_cache_id({"key": {"id": raw}}) == expected


def test_a_send_answers_with_the_bare_id():
    sent = {"status": "success",
            "response": {"id": "true_5511999990000@c.us_3EB0ABC", "ack": 1}}
    assert send_contract.accepted_message_id(sent) == "3EB0ABC"
