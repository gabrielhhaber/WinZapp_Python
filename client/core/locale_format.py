"""Windows regional date/time format detection.

WinZapp used to hardcode a date/time format per UI language (see
"time_fmt"/"date_fmt"/"datetime_fmt" in the translation catalogs) — e.g.
en-US always got 12-hour "06:15 PM" and M/d/yyyy dates, regardless of what
the user actually configured in Windows' Region settings (Settings > Time &
Language > Language & region > Regional format). This reads the real
per-user format strings from Windows via GetLocaleInfoEx and translates them
to Python strftime patterns, falling back to the language-file default
whenever Windows detection isn't available (non-Windows, API failure, or a
pattern this translator doesn't recognize).
"""

import ctypes
import datetime
import functools
import logging
import re
import time
from types import SimpleNamespace

from core.message_time import in_seconds

# LOCALE_NAME_USER_DEFAULT: GetLocaleInfoEx's first argument is a locale
# name; passing NULL (None in ctypes) means "the current user's default
# locale" — exactly the "Regional format" the user picked in Windows.
LOCALE_SSHORTDATE  = 0x0000001F
# LOCALE_SSHORTTIME ("short time", e.g. "HH:mm" / "h:mm tt" — no seconds) is
# what Windows' own clock and the Region settings' "Time formats > Short
# time" field show, matching the "06:15 PM" style example from the feature
# request. LOCALE_STIMEFORMAT ("long time") usually adds seconds and is the
# wrong one to use here. LOCALE_SSHORTTIME needs Windows 10 1903+; fall back
# to LOCALE_STIMEFORMAT on anything older that doesn't recognize it.
LOCALE_SSHORTTIME  = 0x00000079
LOCALE_STIMEFORMAT = 0x00001003
# MUI_LANGUAGE_NAME: makes GetUserPreferredUILanguages() return BCP-47 tags
# ("en-US") instead of LANGIDs — for get_system_ui_language() below.
MUI_LANGUAGE_NAME = 0x8

# Longest-match-first per family, so e.g. "yyyy" is consumed before "yy".
_DATE_TOKENS = [
    ("yyyy", "%Y"), ("yy", "%y"),
    ("MMMM", "%B"), ("MMM", "%b"), ("MM", "%m"), ("M", "%m"),
    ("dddd", "%A"), ("ddd", "%a"), ("dd", "%d"), ("d", "%d"),
    # The era ("A.D."): strftime has no code for it and nobody misses it.
    ("gg", ""), ("g", ""),
]
_TIME_TOKENS = [
    ("HH", "%H"), ("H", "%H"),
    ("hh", "%I"), ("h", "%I"),
    ("mm", "%M"), ("m", "%M"),
    ("ss", "%S"), ("s", "%S"),
    ("tt", "%p"), ("t", "%p"),
]


def _get_windows_locale_pattern(lctype: int) -> str | None:
    """Return the raw Windows format pattern (e.g. "dd/MM/yyyy") for
    *lctype*, or None if unavailable (not on Windows, or the call failed)."""
    try:
        kernel32 = ctypes.windll.kernel32
    except (AttributeError, OSError):
        return None  # not running on Windows
    try:
        size = kernel32.GetLocaleInfoEx(None, lctype, None, 0)
        if size <= 0:
            return None
        buf = ctypes.create_unicode_buffer(size)
        if kernel32.GetLocaleInfoEx(None, lctype, buf, size) <= 0:
            return None
        return buf.value or None
    except Exception:
        return None


def _translate_pattern(pattern: str, tokens: list) -> str:
    """Translate a Windows format pattern into a Python strftime pattern.

    Text between single quotes is literal (Occitan writes the hour "H'h'mm",
    Bulgarian ends a date with "yyyy 'г.'"): it is copied without the quotes and
    never read as tokens, or that h would come out as the hour again. Two quotes
    in a row inside it are one quote. A literal % is doubled for strftime.
    """
    result = []
    i, n = 0, len(pattern)
    while i < n:
        if pattern[i] == "'":
            i += 1
            while i < n:
                if pattern[i] == "'":
                    if not pattern.startswith("''", i):
                        break
                    i += 1
                result.append(_literal(pattern[i]))
                i += 1
            i += 1                      # the closing quote
            continue
        for tok, repl in tokens:
            if pattern.startswith(tok, i):
                result.append(repl)
                i += len(tok)
                break
        else:
            result.append(_literal(pattern[i]))
            i += 1
    return "".join(result).strip()


def _literal(char: str) -> str:
    return "%%" if char == "%" else char


# The user can change the Regional format while WinZapp runs (Settings > Time &
# Language > Region). The patterns are read again at most every few seconds, and
# only when a text asks for one: no timer, no window message hook. Date and time
# are read together, so a text never joins a new date with an old hour, and there
# is a single entry: the cache cannot grow. Two threads reading at once only
# read twice, the tuple is replaced whole.
#
# macOS and Linux put their own _read_date_strftime/_read_time_strftime here
# (macos/winzapp_mac/platform_mac.py, linux/winzapp_linux/platform_linux.py), so
# this rule is the same everywhere.
REGIONAL_FORMAT_TTL_SECONDS = 5.0
_clock = time.monotonic
_regional = {}
_change_watcher = None


def watch_regional_format(callback) -> None:
    """Have *callback()* called when a re-read finds another format, on whatever
    thread asked for the text. The window uses it to write again the rows it
    already shows: 04/03 and 03/04 in one list would be the same day, with
    nothing saying which is which (main_window/regional_format.py). One watcher,
    the last one given; None removes it."""
    global _change_watcher
    _change_watcher = callback


def reread_regional_format() -> None:
    """Read the formats now, whatever their age (the user is back from Windows'
    own Settings); a change reaches the watcher as from any other read."""
    hit = _regional.get("patterns")
    if hit is not None:
        _regional["patterns"] = (float("-inf"), hit[1])
    _patterns()


def _patterns() -> tuple:
    now = _clock()
    hit = _regional.get("patterns")
    if hit is not None and now - hit[0] < REGIONAL_FORMAT_TTL_SECONDS:
        return hit[1]
    old = hit[1] if hit is not None else (None, None)
    # A half that cannot be read now keeps what it last was: one failed call
    # must not turn every date into the app language's format and back.
    value = (_read_date_strftime() or old[0], _read_time_strftime() or old[1])
    _regional["patterns"] = (now, value)
    if hit is not None and value != old and _change_watcher is not None:
        try:
            _change_watcher()
        except Exception:
            logging.exception("[locale_format] the change of regional format was not passed on")
    return value


def _windows_date_strftime() -> str | None:
    return _patterns()[0]


def _windows_time_strftime() -> str | None:
    return _patterns()[1]


def _read_date_strftime() -> str | None:
    try:
        pattern = _get_windows_locale_pattern(LOCALE_SSHORTDATE)
        if not pattern:
            return None
        return _translate_pattern(pattern, _DATE_TOKENS)
    except Exception:
        return None


def _read_time_strftime() -> str | None:
    try:
        pattern = (
            _get_windows_locale_pattern(LOCALE_SSHORTTIME)
            or _get_windows_locale_pattern(LOCALE_STIMEFORMAT)
        )
        if not pattern:
            return None
        return _translate_pattern(pattern, _TIME_TOKENS)
    except Exception:
        return None


def _get_windows_geo_name() -> str | None:
    """Raw two-letter code from GetUserDefaultGeoName (Windows 10 1709+),
    or None off-Windows, on an older Windows build, or on API failure."""
    try:
        kernel32 = ctypes.windll.kernel32
    except (AttributeError, OSError):
        return None
    try:
        size = kernel32.GetUserDefaultGeoName(None, 0)
        if size <= 0:
            return None
        buf = ctypes.create_unicode_buffer(size)
        if kernel32.GetUserDefaultGeoName(buf, size) <= 0:
            return None
        return buf.value or None
    except Exception:
        return None


@functools.lru_cache(maxsize=1)
def get_country_or_region_iso2() -> str | None:
    """ISO 3166-1 alpha-2 code (e.g. "US", "BA") of the user's Windows
    "Country or region" setting — Settings > Time & Language > Language &
    region > Country or region, the field Windows describes as "Windows and
    apps might use your country or region to give you local content". None
    off-Windows or on API failure.

    Deliberately NOT the "Regional format" locale that get_date_format() /
    get_time_format() below use (GetUserDefaultLocaleName, reached via
    GetLocaleInfoEx(NULL, ...)): the two Windows settings are independent.
    A machine can have an English "Regional format" (it defaults to
    whatever the UI language was at install time and most people never
    change it) while "Country or region" is set to the user's actual
    location. Reading Regional format here — an earlier version of this
    function did — silently ignored a correctly-configured Country or
    region and kept resolving to the Regional format's country instead;
    reported live as the pairing dialog's country selector defaulting to
    the United States on a machine whose Country or region was set to
    Bosnia and Herzegovina. GetUserDefaultGeoName reads the Country or
    region field directly, with no dependency on any language setting."""
    try:
        code = _get_windows_geo_name()
        return code.upper() if code else None
    except Exception:
        return None


def _get_windows_ui_language_raw() -> str | None:
    """Raw top-priority tag from GetUserPreferredUILanguages, or None
    off-Windows or on API failure."""
    try:
        kernel32 = ctypes.windll.kernel32
    except (AttributeError, OSError):
        return None
    try:
        num_languages = ctypes.c_ulong(0)
        buf_len = ctypes.c_ulong(0)
        if not kernel32.GetUserPreferredUILanguages(
            MUI_LANGUAGE_NAME, ctypes.byref(num_languages), None, ctypes.byref(buf_len)
        ) or buf_len.value == 0:
            return None
        buf = ctypes.create_unicode_buffer(buf_len.value)
        if not kernel32.GetUserPreferredUILanguages(
            MUI_LANGUAGE_NAME, ctypes.byref(num_languages), buf, ctypes.byref(buf_len)
        ) or num_languages.value == 0:
            return None
        # buf is a MULTI_SZ (a list of NUL-terminated strings, double-NUL
        # terminated); wstring_at() with no length reads up to the first
        # embedded NUL, i.e. just the top-priority language.
        return ctypes.wstring_at(buf) or None
    except Exception:
        return None


@functools.lru_cache(maxsize=1)
def get_system_ui_language() -> str | None:
    """BCP-47 tag (e.g. "en-US") of the user's top-priority Windows display
    language (GetUserPreferredUILanguages), or None off-Windows or on API
    failure.

    Also independent of get_country_or_region_iso2() and of "Regional
    format" above — this is the actual "Windows display language" setting.
    Used only to pick a sensible default in the first-run language picker
    (ui/dialogs/language_dialog.py), which has no saved language to read
    from I18n yet."""
    try:
        return _get_windows_ui_language_raw()
    except Exception:
        return None


def get_date_format(fallback: str) -> str:
    """strftime pattern for a short date, from Windows' Regional format
    settings if available, else *fallback* (the app's per-language default)."""
    return _windows_date_strftime() or fallback


def get_time_format(fallback: str) -> str:
    """strftime pattern for a time-of-day, from Windows' Regional format
    settings if available, else *fallback*."""
    return _windows_time_strftime() or fallback


def get_datetime_format(fallback: str) -> str:
    """strftime pattern combining Windows' short date + time formats, else
    *fallback* when either half couldn't be detected."""
    date_fmt = _windows_date_strftime()
    time_fmt = _windows_time_strftime()
    if not date_fmt or not time_fmt:
        return fallback
    return f"{date_fmt} {time_fmt}"


# What the language file gives when Windows cannot say, and what is used when
# there is no usable language file either (the import of a local history runs
# with a bare translator in some paths). The only place that names these keys:
# tests/test_user_time_is_central.py checks it in the catalog.
def _app_format(t, parts: str) -> str:
    # Asked through a name "i18n" because the catalog tools record only that call.
    i18n = SimpleNamespace(t=t)
    ask, default = {
        "date": (lambda: i18n.t("date_fmt"), "%d/%m/%Y"),
        "time": (lambda: i18n.t("time_fmt"), "%H:%M"),
        "datetime": (lambda: i18n.t("datetime_fmt"), "%d/%m/%Y %H:%M"),
    }[parts]
    try:
        found = ask()
    except (KeyError, TypeError):       # no such key, or no translator
        return default
    return found if isinstance(found, str) and "%" in found else default


def regional_pattern(t, parts: str = "datetime") -> str:
    """The strftime pattern of a date and time ("datetime"), a "date", a "time"
    or a month with its year ("month"), as the Regional format writes them.

    *t* is the translator (``i18n.t``), asked only for the app language's format,
    the fallback. For one text use moment_text() or written(); this is for a loop
    that writes many rows with one pattern.
    """
    if parts == "date":
        return get_date_format(_app_format(t, "date"))
    if parts == "time":
        return get_time_format(_app_format(t, "time"))
    if parts == "month":
        return _month_pattern(regional_pattern(t, "date"))
    return get_datetime_format(_app_format(t, "datetime"))


def _month_pattern(date_pattern: str) -> str:
    """Month and year in the order and with the separator of *date_pattern*.

    Windows has a "year month" format of its own, but it writes the month by
    name, and strftime would say that name in English."""
    order = re.findall(r"%[mbByY]", date_pattern)
    pieces = re.split(r"%[mbByY]", date_pattern)
    if len(order) != 2 or (order[0] in ("%y", "%Y")) == (order[1] in ("%y", "%Y")):
        return "%m/%Y"
    # What is between them, up to the day when the day is there (M/d/yyyy).
    between = re.split(r"%[aAd]", pieces[1])[0]
    # A word after them belongs to the month or the year; a separator does not.
    after = re.split(r"%[aAd]", pieces[2])[0].rstrip()
    after = after if any(c.isalpha() for c in after) else ""
    year_first = order[0] in ("%y", "%Y")
    return (f"%Y{between}%m" if year_first else f"%m{between}%Y") + after


def typed_pattern(t, parts: str) -> str:
    """regional_pattern() for a "date" or a "time" the user types in a field.

    Only a pattern that reads back what it writes is used. "h:mm" without AM/PM
    is allowed in Windows: 17:00 would be offered as 05:00 and read as five in
    the morning, so a message would leave twelve hours early. The app language's
    format is used then. Read it ONCE when the window opens and keep it: the
    example the user was shown and the field must be the same format, even if
    Windows changes meanwhile.
    """
    pattern = regional_pattern(t, parts)
    sample = datetime.datetime(2033, 11, 22, 17, 45)
    try:
        # A date without its year cannot be read back (strptime warns about it).
        if parts == "date" and not re.search("%[yY]", pattern):
            raise ValueError("no year")
        read = datetime.datetime.strptime(sample.strftime(pattern), pattern)
        good = (read.date() == sample.date() if parts == "date" else
                (read.hour, read.minute) == (sample.hour, sample.minute))
    except (ValueError, re.error):      # re.error: a field written twice ("HH:mm HH")
        good = False
    if good:
        return pattern
    return _app_format(t, parts)


def written(moment, i18n, parts: str = "datetime") -> str:
    """A ``datetime``, ``date`` or ``time`` as the user's Regional format writes
    it; *parts* as in regional_pattern()."""
    return moment.strftime(regional_pattern(i18n.t, parts))


def moment_text(seconds, i18n, parts: str = "datetime") -> str:
    """A Unix time as the user's Regional format writes it.

    *parts* is "datetime", "date", "time" or "month". "" for a missing or
    unusable time; one in milliseconds is understood (core/message_time.py).
    This and written() are the way to show a clock time or a date to the user: do
    not call strftime with a pattern of your own for text people read (a log line
    or a file name may; see docs/development/shared-code.md).
    """
    if not seconds:
        return ""
    try:
        moment = datetime.datetime.fromtimestamp(in_seconds(float(seconds)))
    except (ValueError, OSError, OverflowError, TypeError):
        return ""
    return written(moment, i18n, parts)


def preview_time_text(seconds, i18n, today=None) -> str:
    """The time a chat-list preview ends with: the hour for today, date and
    hour before that; "" without a usable timestamp."""
    return _today_or(seconds, i18n, "datetime", today)


def row_time_text(seconds, i18n, today=None) -> str:
    """The hour for today, only the date before that, as WhatsApp's own chat
    list; "" without a usable timestamp."""
    return _today_or(seconds, i18n, "date", today)


def _today_or(seconds, i18n, earlier: str, today) -> str:
    if not seconds:
        return ""
    try:
        moment = datetime.datetime.fromtimestamp(in_seconds(float(seconds)))
    except (ValueError, OSError, OverflowError, TypeError):
        return ""
    is_today = moment.date() == (today or datetime.datetime.now().date())
    return written(moment, i18n, "time" if is_today else earlier)


def speed_text(speed: float, i18n) -> str:
    """A playback speed as a locale-sensitive label ("1,5×")."""
    return f"{speed:.1f}".replace(".", i18n.t("decimal_separator")) + "×"
