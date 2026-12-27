"""A length of time as a full, localized sentence fragment, for screen readers.

"1 minute and 40 seconds of 2 minutes and 29 seconds": the value NVDA reads
from the playback slider. Pure logic with no wx import so each language's
agreement (one / few / many ...) is testable directly.

Units are written out in full, parts that are zero are left out ("5 minutes",
not "5 minutes and 0 seconds"), and the noun agrees with the number through a
per-language plural category (CLDR rules). The catalogs carry one string per
unit and category (`spoken_duration_minutes_few` ...) because the translation
API has no gettext plural entries.
"""

UNITS = ("hours", "minutes", "seconds")
CATEGORIES = ("one", "two", "few", "many", "other")


def plural_category(language: str, n: int) -> str:
    """CLDR plural category of the whole number *n* in *language*."""
    base = (language or "").split("-")[0].lower()
    if base == "pt":
        # Spoken "0 segundos", not CLDR's "0 segundo".
        return "one" if n == 1 else "other"
    if base in ("ru", "uk", "bs", "hr", "sr"):
        if n % 10 == 1 and n % 100 != 11:
            return "one"
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return "few"
        # CLDR: Russian and Ukrainian call the rest "many"; Bosnian, Croatian
        # and Serbian (one, few, other for whole numbers) call it "other".
        return "many" if base in ("ru", "uk") else "other"
    if base == "pl":
        if n == 1:
            return "one"
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return "few"
        return "many"
    if base == "cs":
        if n == 1:
            return "one"
        return "few" if 2 <= n <= 4 else "other"
    if base == "ro":
        if n == 1:
            return "one"
        if n == 0 or 2 <= n % 100 <= 19:
            return "few"
        return "other"
    if base == "ar":
        if n == 1:
            return "one"
        if n == 2:
            return "two"
        if 3 <= n % 100 <= 10:
            return "few"
        if 11 <= n % 100 <= 99:
            return "many"
        return "other"
    # en, es, it, tr and anything else.
    return "one" if n == 1 else "other"


def _split(seconds: int):
    return seconds // 3600, (seconds % 3600) // 60, seconds % 60


def spoken_duration(seconds, translate, language: str) -> str:
    """"1 hour, 4 minutes and 19 seconds"; "" for an unknown (None/negative) length.

    *translate* is ``i18n.t``; *language* the locale code picking the plural
    category. Zero parts are omitted, except that a length of 0 reads
    "0 seconds".
    """
    try:
        total = int(seconds)
    except (TypeError, ValueError):
        return ""
    if total < 0:
        return ""
    values = _split(total)
    parts = []
    for unit, value in zip(UNITS, values):
        if value:
            key = f"spoken_duration_{unit}_{plural_category(language, value)}"
            parts.append(translate(key).format(count=value))
    if not parts:
        key = f"spoken_duration_seconds_{plural_category(language, 0)}"
        return translate(key).format(count=0)
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 3:
        head = translate("spoken_duration_join_comma").format(first=parts[0], second=parts[1])
        return translate("spoken_duration_join_and").format(first=head, second=parts[2])
    return translate("spoken_duration_join_and").format(first=parts[0], second=parts[1])


def spoken_progress(current_seconds, total_seconds, translate, language: str) -> str:
    """"1 minute and 40 seconds of 2 minutes and 29 seconds", or "" if the
    total is unknown. *current_seconds* is clamped into [0, total]."""
    try:
        total = int(total_seconds)
    except (TypeError, ValueError):
        return ""
    if total <= 0:
        return ""
    try:
        current = max(0, min(total, int(current_seconds)))
    except (TypeError, ValueError):
        current = 0
    return translate("spoken_progress_value").format(
        current=spoken_duration(current, translate, language),
        total=spoken_duration(total, translate, language),
    )
