"""What a channel's and a group's invitation share (core/invite_fields.py)."""

import pytest

from core import invite_fields


@pytest.mark.parametrize("value, expected", [
    ("1@g.us", "1@g.us"), ({"_serialized": "1@g.us"}, "1@g.us"),
    ({"_serialized": "", "user": "1", "server": "g.us"}, "1@g.us"),
    ({"user": "1"}, ""), ({}, ""), (None, ""), (5, ""),
])
def test_an_id_in_any_shape_becomes_text(value, expected):
    assert invite_fields.wid_text(value) == expected


@pytest.mark.parametrize("value, expected", [
    (1700000000, {"inviteExpiration": 1700000000}), ("7", {"inviteExpiration": 7}),
    (0, {}), (None, {}), ("x", {}), ([], {}),
])
def test_the_expiration_is_only_there_when_the_invitation_ends(value, expected):
    assert invite_fields.expiration_field(value) == expected


def test_only_the_asked_types_have_content():
    msg = {"messageType": "a", "message": {"a": {"caption": "hi"}}}
    assert invite_fields.content_of(msg, ("a", "b")) == {"caption": "hi"}
    assert invite_fields.content_of(msg, ("b",)) == {}
    assert invite_fields.content_of({"messageType": "a", "message": {"a": "x"}}, ("a",)) == {}
    assert invite_fields.content_of(None, ("a",)) == {}


def test_the_inviters_words_follow_the_text():
    assert invite_fields.with_caption("Row", {"caption": " come in "}) == "Row. come in"
    assert invite_fields.with_caption("Row", {"caption": "  "}) == invite_fields.with_caption("Row", {}) == "Row"
