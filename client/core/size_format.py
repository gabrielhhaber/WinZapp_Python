"""File and storage sizes for people to read: decimal units, whole bytes inside.

1 MB is 1000000 bytes and 1 GB is 1000000000 bytes (SI, as macOS Finder writes
them). Windows Explorer divides by 1024 and still writes "MB"/"GB"; WinZapp
does not, so a number here matches the one the drive maker and Finder give. The
sums are made in bytes and rounded once, here, when the text is made.
"""

from decimal import ROUND_HALF_UP, Decimal

MB = 1_000_000
GB = 1_000_000_000
_SMALLEST = Decimal("0.01")


def _places(value: Decimal) -> int:
    """Decimal places that keep three significant digits at least, at most two."""
    if value < 10:
        return 2
    return 1 if value < 100 else 0


def format_size(num_bytes, gigabytes: bool = False, decimal_separator: str = ".") -> str:
    """"12.5 MB" or "1.20 GB"; "" when the size is not known.

    0 reads "0 MB"; something smaller than a hundredth of the unit reads
    "<0.01 MB", so a small file is never shown as nothing. A missing, negative
    or non-integer size gives "" (unknown is not zero).
    """
    if isinstance(num_bytes, bool) or not isinstance(num_bytes, int) or num_bytes < 0:
        return ""
    unit, size = ("GB", GB) if gigabytes else ("MB", MB)
    if num_bytes == 0:
        return f"0 {unit}"
    value = Decimal(num_bytes) / Decimal(size)
    if value < _SMALLEST:
        return f"<0.01 {unit}".replace(".", decimal_separator)
    shown = value.quantize(Decimal(1).scaleb(-_places(value)), rounding=ROUND_HALF_UP)
    if shown >= 10 and _places(shown) != _places(value):
        shown = value.quantize(Decimal(1).scaleb(-_places(shown)), rounding=ROUND_HALF_UP)
    return f"{shown:f} {unit}".replace(".", decimal_separator)
