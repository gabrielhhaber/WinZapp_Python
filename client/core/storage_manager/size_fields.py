"""Size fields of the Storage manager: typed in decimal MB or GB, kept in bytes.

The preferences and the rules store whole bytes (warning_bytes, target_bytes,
Rule.minimum); the field is only a way to show and edit them. A field that is
left alone must give back the stored bytes untouched, so what the person sees
is rounded (to the kilobyte) and the bytes are written only when the text
changed. 2 GiB stays 2147483648 bytes however often Save is pressed.
"""

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from core.size_format import GB, MB

MAXIMUM_BYTES = 10**15


def unit_name(gigabytes: bool) -> str:
    return "GB" if gigabytes else "MB"


def _scale(gigabytes: bool) -> Decimal:
    return Decimal(GB if gigabytes else MB)


def field_text(num_bytes: int, gigabytes: bool, separator: str = ".") -> str:
    """The bytes as the field shows them: no trailing zeros, one kilobyte of precision."""
    exact = Decimal(num_bytes) / _scale(gigabytes)
    places = Decimal(1).scaleb(-6 if gigabytes else -3)
    shown = exact.quantize(places, rounding=ROUND_HALF_UP)
    if exact and not shown:
        shown = exact           # under half a kilobyte: show it, not "0"
    text = format(shown.normalize(), "f")
    return text.replace(".", separator)


# "2.000" where the decimals take a comma, "2,000" where they take a point.
# \d and not [0-9]: Decimal reads the digits of every script, so must this.
_THOUSANDS = re.compile(r"(\d{1,3})([.,])\d{3}")


def typed_number(text, separator: str = ".") -> Decimal:
    """What was typed, "," or "." for the decimals; ValueError for empty,
    negative, not a finite number, or thousands: where the decimals take a
    comma, "2.000" was meant as two thousand and would be read as 2."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("missing number")
    thousands = _THOUSANDS.fullmatch(text.strip())
    if thousands and int(thousands.group(1)) and thousands.group(2) != separator:
        raise ValueError("thousands separator")
    try:
        value = Decimal(text.strip().replace(",", "."))
    except InvalidOperation:
        raise ValueError("not a number") from None
    if not value.is_finite() or value < 0:
        raise ValueError("number outside range")
    return value


def parse_bytes(text, gigabytes: bool, separator: str = ".", maximum: int = MAXIMUM_BYTES) -> int:
    """Whole bytes of what was typed; ValueError for empty, negative or too large,
    for thousands (see typed_number) and for a number so small that
    it would become 0, which means "no limit" in every one of these fields."""
    value = typed_number(text, separator)
    # Compared before any multiplication or int(): "1e999999999" overflows the
    # decimal context and "1e100000000" would build a huge int and freeze the UI.
    try:
        if value > Decimal(maximum) / _scale(gigabytes):
            raise ValueError("number outside range")
        size = int(value * _scale(gigabytes))
    except ArithmeticError:
        raise ValueError("number outside range") from None
    if size > maximum or (value and not size):
        raise ValueError("number outside range")
    return size


def read_field(text, shown: str, stored: int, gigabytes: bool, separator: str = ".",
               maximum: int = MAXIMUM_BYTES) -> int:
    """The stored bytes when the text is the one first shown, else what was typed."""
    if isinstance(text, str) and text.strip() == shown.strip():
        return stored
    return parse_bytes(text, gigabytes, separator, maximum)
