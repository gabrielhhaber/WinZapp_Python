"""Sizes people read: decimal units, one rounding, small is never zero."""

import pytest

from core.size_format import format_size


@pytest.mark.parametrize("n, gb, want", [
    (0, False, "0 MB"), (0, True, "0 GB"),
    (1, False, "<0.01 MB"), (9_999, False, "<0.01 MB"), (10_000, False, "0.01 MB"),
    (1_000_000, False, "1.00 MB"), (1_500_000, False, "1.50 MB"),
    (12_340_000, False, "12.3 MB"), (123_400_000, False, "123 MB"),
    (999_999_999, False, "1000 MB"),
    # A small file keeps its size with the GB option on, a disk is short without it.
    (1, True, "<0.01 MB"), (5_000_000, True, "5.00 MB"), (9_999_999, True, "10.0 MB"),
    (14_900_000, True, "14.9 MB"), (99_999_999, True, "100 MB"), (100_000_000, True, "0.10 GB"),
    (99_999_999_999, False, "100000 MB"), (100_000_000_000, False, "100 GB"),
    (512_110_190_592, False, "512 GB"),
    (1_000_000_000, True, "1.00 GB"), (1_073_741_824, True, "1.07 GB"),
    (250_000_000_000, True, "250 GB"),
])
def test_decimal_units(n, gb, want):
    assert format_size(n, gb) == want


def test_the_decimal_separator_follows_the_language():
    assert format_size(1_500_000, False, ",") == "1,50 MB"
    assert format_size(1, False, ",") == "<0,01 MB"


@pytest.mark.parametrize("bad", [None, -1, 1.5, "10", True])
def test_an_unknown_size_is_not_zero(bad):
    assert format_size(bad) == ""


def test_a_sum_is_made_in_bytes_and_rounded_once():
    parts = [4_999_999] * 3        # each reads 5.00 MB, together 15.0 MB
    assert format_size(sum(parts)) == "15.0 MB"
    parts = [199_999_999] * 3      # each reads 0.20 GB, together 0.60 GB
    assert format_size(sum(parts), True) == "0.60 GB"


def test_the_two_definitions_differ_as_documented():
    # 1 MiB is 1048576 bytes: it reads 1.05 MB, not 1.00 MB.
    assert format_size(1_048_576) == "1.05 MB"
