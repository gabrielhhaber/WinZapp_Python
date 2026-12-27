"""The entries of a call device box (core/call_device_choices.py)."""

from core.call_device_choices import device_choices

DEFAULT = "Default"


def test_no_saved_device_selects_default():
    assert device_choices(["Cam A", "Cam B"], "", DEFAULT) == (["Default", "Cam A", "Cam B"], 0)


def test_a_listed_saved_device_is_selected():
    assert device_choices(["Cam A", "Cam B"], "Cam B", DEFAULT)[1] == 2


def test_an_unplugged_saved_device_stays_listed():
    choices, index = device_choices([], "Cam Z", DEFAULT)
    assert choices == ["Default", "Cam Z"] and index == 1


def test_a_name_that_differs_by_parentheses_or_case_is_not_listed_twice():
    choices, index = device_choices(["Mic (USB)"], "mic USB", DEFAULT)
    assert choices == ["Default", "Mic (USB)"] and index == 1


def test_filling_the_box_again_keeps_the_choice():
    first, index = device_choices([], "Cam B", DEFAULT)
    chosen = first[index]
    later, later_index = device_choices(["Cam A", "Cam B"], chosen, DEFAULT)
    assert later[later_index] == "Cam B" and later.count("Cam B") == 1
