"""core/list_order.py: moving one entry of an ordered list by one place."""

from core import message_copy_format
from core.list_order import moved


def test_moved_swaps_and_stays_put_at_the_ends():
    items = ["a", "b", "c"]
    assert moved(items, 1, -1) == (["b", "a", "c"], 0)
    assert moved(items, 1, 1) == (["a", "c", "b"], 2)
    assert moved(items, 0, -1) == (items, 0)
    assert moved(items, 2, 1) == (items, 2)
    assert items == ["a", "b", "c"]  # a copy is moved, never the list given


def test_a_row_that_is_not_there_moves_nothing():
    order = ["a", "b"]
    assert moved(order, -1, 1)[0] == order
    assert message_copy_format.move_field(order, -1, 1) == -1
    assert order == ["a", "b"]


def test_the_copy_format_moves_its_own_list():
    order = ["a", "b", "c"]
    assert message_copy_format.move_field(order, 0, 1) == 1
    assert order == ["b", "a", "c"]
