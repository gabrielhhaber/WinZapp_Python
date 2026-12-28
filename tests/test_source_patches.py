"""core/source_patches.py: each pair applied once and on its own."""

from core.source_patches import apply_pairs

PAIRS = (("a1", "A1"), ("b1", "B1"))


def test_applied_then_already_there():
    first = apply_pairs("a1 b1", PAIRS)
    assert first == ("A1 B1", 2, 0, 0)
    assert apply_pairs(first.content, PAIRS) == ("A1 B1", 0, 2, 0)


def test_a_pair_that_matches_nothing_does_not_stop_the_others():
    assert apply_pairs("zz b1", PAIRS) == ("zz B1", 1, 0, 1)


def test_an_alternative_upstream_text_becomes_the_same_patched_one():
    assert apply_pairs("a2 b1", PAIRS, (("a2",), ())) == ("A1 B1", 2, 0, 0)


def test_only_the_first_occurrence_is_replaced():
    assert apply_pairs("a1 a1", PAIRS[:1]).content == "A1 a1"
