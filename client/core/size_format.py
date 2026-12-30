"""File and storage sizes for people to read: decimal units, whole bytes inside.

1 MB is 1000000 bytes and 1 GB is 1000000000 bytes (SI, as macOS Finder writes
them). Windows Explorer divides by 1024 and still writes "MB"/"GB"; WinZapp
does not, so a number here matches the one the drive maker and Finder give. The
sums are made in bytes and rounded once, here, when the text is made.
"""

from decimal import ROUND_HALF_UP, Decimal

MB = 1_000_000
GB = 1_000_000_000
# From here on a number of MB is too long to take in when heard ("512110 MB").
_LARGE = 100 * GB
_SMALLEST = Decimal("0.01")
# Below this a number of GB has one digit left (a video of 14.9 MB: "0.01 GB").
_SMALLEST_GB = GB // 10


def _places(value: Decimal) -> int:
    """Decimal places that keep three significant digits at least, at most two."""
    if value < 10:
        return 2
    return 1 if value < 100 else 0


def format_size(num_bytes, gigabytes: bool = False, decimal_separator: str = ".") -> str:
    """"12.5 MB" or "1.20 GB"; "" when the size is not known.

    *gigabytes* is the unit asked for, not a promise: in GB a voice message or a
    photo would all read "<0.01 GB", so under a tenth of a GB the size is in
    MB; in MB a disk would read "512110 MB", so from 100 GB on it is in GB.

    0 reads "0 MB"; something smaller than a hundredth of a MB reads
    "<0.01 MB", so a small file is never shown as nothing. A missing, negative
    or non-integer size gives "" (unknown is not zero).
    """
    if isinstance(num_bytes, bool) or not isinstance(num_bytes, int) or num_bytes < 0:
        return ""
    if num_bytes == 0:
        return "0 GB" if gigabytes else "0 MB"
    in_gb = num_bytes >= _SMALLEST_GB if gigabytes else num_bytes >= _LARGE
    unit, size = ("GB", GB) if in_gb else ("MB", MB)
    value = Decimal(num_bytes) / Decimal(size)
    if value < _SMALLEST:
        return f"<0.01 {unit}".replace(".", decimal_separator)
    shown = value.quantize(Decimal(1).scaleb(-_places(value)), rounding=ROUND_HALF_UP)
    if shown >= 10 and _places(shown) != _places(value):
        shown = value.quantize(Decimal(1).scaleb(-_places(shown)), rounding=ROUND_HALF_UP)
    return f"{shown:f} {unit}".replace(".", decimal_separator)
