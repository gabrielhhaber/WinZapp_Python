"""Pure logic of the self-correcting number fields (issue #1170)."""
import pytest

from ui.dialogs.numeric_fields import (
    clamp_to_range, exceeds_maximum, parse_whole_number, settle_text)


@pytest.mark.parametrize("text, expected", [
    ("12", 12), (" 7 ", 7), ("", None), ("abc", None), ("1.5", None), ("-", None), (None, None),
])
def test_parse_whole_number(text, expected):
    assert parse_whole_number(text) == expected


@pytest.mark.parametrize("text", ["10000", "51552"])
def test_typing_past_the_maximum_is_caught_at_once(text):
    assert exceeds_maximum(text, 1000)
    assert settle_text(text, 1, 1000, 200) == 1000


def test_a_short_prefix_is_not_cut_while_typing():
    # "8" on the way to "8080" in a 1024..65535 field is below the minimum:
    # only settling (focus lost) raises it.
    assert not exceeds_maximum("8", 65535)
    assert settle_text("8", 1024, 65535, 6300) == 1024


@pytest.mark.parametrize("text", ["", "abc", "1.5", "-"])
def test_text_that_is_not_a_number_settles_on_the_last_good_value(text):
    assert settle_text(text, 1, 1000, 200) == 200


def test_the_fallback_is_itself_kept_in_range():
    assert settle_text("", 1, 1000, 5000) == 1000


def test_zero_stays_valid_where_the_range_starts_at_zero():
    assert settle_text("0", 0, 36500, 30) == 0
    assert clamp_to_range(-4, 0, 36500) == 0


class _Spin:
    def __init__(self, text, value=0, last_good=200):
        self.text, self.value, self.winzapp_last_good = text, value, last_good
        self.sets = []

    def GetTextValue(self):
        return self.text

    def GetValue(self):
        return self.value

    def SetValue(self, v):
        self.sets.append(v)
        self.value = v
        self.text = str(v)


class _Event:
    def Skip(self):
        pass


def test_read_number_clamps_raw_text_and_falls_back():
    from ui.dialogs.numeric_fields import read_number
    assert read_number(_Spin("51552"), 1, 1000) == 1000
    assert read_number(_Spin(""), 1, 1000) == 200
    assert read_number(_Spin("0"), 1, 1000) == 1


def test_typing_past_the_maximum_sets_the_maximum_once():
    from ui.dialogs.numeric_fields import _on_text
    spin = _Spin("10000")
    _on_text(spin, 1, 1000, _Event())
    assert spin.sets == [1000] and spin.winzapp_last_good == 1000


def test_kill_focus_on_an_empty_field_restores_the_last_good_value():
    from ui.dialogs.numeric_fields import _on_kill_focus
    spin = _Spin("", last_good=300)
    _on_kill_focus(spin, 1, 1000, _Event())
    assert spin.sets == [300]
