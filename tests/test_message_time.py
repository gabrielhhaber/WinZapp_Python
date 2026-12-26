"""One rule for a WhatsApp timestamp's unit (core/message_time.py)."""

import pytest

from core.message_time import (
    MILLISECONDS_ABOVE, in_seconds, message_seconds, message_timestamp, timestamp_seconds)

SECONDS = 1_700_000_000
MILLIS = 1_700_000_000_123


@pytest.mark.parametrize("value, expected", [
    (SECONDS, SECONDS), (MILLIS, SECONDS), (0, 0), (-5, -5),
    (MILLISECONDS_ABOVE, MILLISECONDS_ABOVE), (MILLISECONDS_ABOVE + 1, 1_000_000_000),
])
def test_only_the_unit_is_settled(value, expected):
    assert in_seconds(value) == expected


def test_what_is_not_a_number_is_left_to_the_caller():
    with pytest.raises(TypeError):
        in_seconds("1700000000")


@pytest.mark.parametrize("value, expected", [
    (str(MILLIS), SECONDS), (SECONDS + 0.9, SECONDS), (None, 0), ("", 0), ("x", 0), ([], 0), ({"a": 1}, 0),
])
def test_an_unreadable_time_is_zero(value, expected):
    assert timestamp_seconds(value) == expected


def test_a_record_answers_whichever_key_it_arrived_under():
    assert message_timestamp({"messageTimestamp": MILLIS, "timestamp": 1, "t": 2}) == MILLIS
    assert message_timestamp({"messageTimestamp": 0, "timestamp": "7", "t": 2}) == 7
    assert message_timestamp({"t": 2}) == 2
    assert message_timestamp({"messageTimestamp": "x"}) == message_timestamp({}) == message_timestamp(None) == 0


def test_a_record_in_seconds():
    assert message_seconds({"messageTimestamp": "1700000000"}) == SECONDS
    assert message_seconds({"messageTimestamp": MILLIS}) == SECONDS
    assert message_seconds({"messageTimestamp": "x"}) == message_seconds(None) == 0
