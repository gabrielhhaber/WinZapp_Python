"""The name the account knows a contact by (contact_names.py)."""
import pytest

from contact_names import known_name


@pytest.mark.parametrize("found, expected", [
    ({"name": "Ana Souza", "pushname": "ana"}, "Ana Souza"), ({"name": "", "pushname": "ana"}, "ana"),
    ({"pushname": "ana"}, "ana"), ({}, ""), (None, "")])
def test_the_saved_name_comes_before_the_nickname(found, expected):
    assert known_name(found) == expected
