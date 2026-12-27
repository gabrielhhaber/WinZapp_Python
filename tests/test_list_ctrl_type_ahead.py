"""Type-ahead in the conversation lists skips the unsaved-contact "~"."""
from core.list_ctrl_type_ahead import searchable_row_text, type_ahead_target


def test_mark_is_skipped():
    assert searchable_row_text("~Maria") == "Maria"
    assert searchable_row_text("Maria") == "Maria"
    assert searchable_row_text("") == ""


def test_letter_reaches_unsaved_contacts():
    rows = ["Ana", "~Bruno", "Carlos", "~Beatriz"]
    assert type_ahead_target(rows, 0, "b") == (1, "b")
    assert type_ahead_target(rows, 1, "b") == (3, "b")  # repeats cycle
    assert type_ahead_target(rows, 0, "be") == (3, "be")


def test_no_match():
    assert type_ahead_target(["Ana", "~Bruno"], 0, "z")[0] is None
