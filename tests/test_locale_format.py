"""Tests for core.locale_format — GitHub issue #14.

WinZapp used to hardcode date/time display formats per UI language
("time_fmt"/"date_fmt"/"datetime_fmt" in the translation catalogs), ignoring
whatever the user actually configured in Windows' Region settings. This
reads the real per-user pattern via GetLocaleInfoEx and translates the
Windows format tokens (yyyy/MM/dd, HH/mm/tt, ...) to Python strftime codes,
falling back to the language-file default whenever detection fails.

_translate_pattern() and the fallback behavior of get_*_format() are pure
functions — exercised directly. The actual ctypes/GetLocaleInfoEx call is
monkeypatched so these tests aren't dependent on this machine's Windows
Region settings.
"""

import pytest

from core import locale_format as lf


@pytest.fixture(autouse=True)
def _clear_cache():
    """The date and time patterns are kept for a few seconds, and
    get_country_or_region_iso2() / get_system_ui_language() for the whole run —
    clear between tests so monkeypatching their underlying raw getters actually
    takes effect each time. The watcher of a test never outlives it."""
    lf._regional.clear()
    lf.watch_regional_format(None)
    lf.get_country_or_region_iso2.cache_clear()
    lf.get_system_ui_language.cache_clear()
    yield
    lf._regional.clear()
    lf.watch_regional_format(None)
    lf.get_country_or_region_iso2.cache_clear()
    lf.get_system_ui_language.cache_clear()


class TestTranslatePattern:
    def test_date_tokens(self):
        assert lf._translate_pattern("dd/MM/yyyy", lf._DATE_TOKENS) == "%d/%m/%Y"
        assert lf._translate_pattern("M/d/yyyy", lf._DATE_TOKENS) == "%m/%d/%Y"
        assert lf._translate_pattern("yyyy-MM-dd", lf._DATE_TOKENS) == "%Y-%m-%d"

    def test_longest_token_wins_yyyy_before_yy(self):
        assert lf._translate_pattern("yyyy", lf._DATE_TOKENS) == "%Y"
        assert lf._translate_pattern("yy", lf._DATE_TOKENS) == "%y"

    def test_month_name_variants(self):
        assert lf._translate_pattern("dd MMMM yyyy", lf._DATE_TOKENS) == "%d %B %Y"
        assert lf._translate_pattern("dd MMM yyyy", lf._DATE_TOKENS) == "%d %b %Y"

    def test_time_tokens_24h(self):
        assert lf._translate_pattern("HH:mm", lf._TIME_TOKENS) == "%H:%M"
        assert lf._translate_pattern("HH:mm:ss", lf._TIME_TOKENS) == "%H:%M:%S"

    def test_time_tokens_12h_with_am_pm(self):
        assert lf._translate_pattern("h:mm tt", lf._TIME_TOKENS) == "%I:%M %p"
        assert lf._translate_pattern("hh:mm:ss tt", lf._TIME_TOKENS) == "%I:%M:%S %p"

    def test_unrecognized_characters_pass_through_literally(self):
        assert lf._translate_pattern("yyyy年MM月dd日", lf._DATE_TOKENS) == "%Y年%m月%d日"

    @pytest.mark.parametrize("tokens, pattern, expected", [
        ("time", "HH'h'mm", "%Hh%M"),               # was "%H'%I'%M": 17'05'05
        ("time", "H:mm 'hodź'.", "%H:%M hodź."),
        ("time", "h 'o''clock' tt", "%I o'clock %p"),
        ("time", "HH:mm '", "%H:%M"),               # a quote never closed
        ("date", "d.M.yyyy 'г.'", "%d.%m.%Y г."),
        ("date", "dd/MM/yyyy gg", "%d/%m/%Y"),
        ("date", "dd/MM/yyyy '100%'", "%d/%m/%Y 100%%"),
    ])
    def test_quoted_text_is_copied_and_never_read_as_tokens(self, tokens, pattern, expected):
        table = lf._TIME_TOKENS if tokens == "time" else lf._DATE_TOKENS
        assert lf._translate_pattern(pattern, table) == expected


class TestGetFormatsUseWindowsWhenAvailable:
    def test_get_date_format_translates_the_detected_pattern(self, monkeypatch):
        monkeypatch.setattr(lf, "_get_windows_locale_pattern", lambda lctype: "M/d/yyyy")
        assert lf.get_date_format("fallback") == "%m/%d/%Y"

    def test_get_time_format_prefers_short_time_over_long_time(self, monkeypatch):
        def _fake(lctype):
            return "HH:mm" if lctype == lf.LOCALE_SSHORTTIME else "HH:mm:ss"
        monkeypatch.setattr(lf, "_get_windows_locale_pattern", _fake)
        assert lf.get_time_format("fallback") == "%H:%M"

    def test_get_time_format_falls_back_to_long_time_on_older_windows(self, monkeypatch):
        def _fake(lctype):
            return None if lctype == lf.LOCALE_SSHORTTIME else "h:mm:ss tt"
        monkeypatch.setattr(lf, "_get_windows_locale_pattern", _fake)
        assert lf.get_time_format("fallback") == "%I:%M:%S %p"

    def test_get_datetime_format_combines_date_and_time(self, monkeypatch):
        def _fake(lctype):
            if lctype == lf.LOCALE_SSHORTDATE:
                return "dd/MM/yyyy"
            return "HH:mm"
        monkeypatch.setattr(lf, "_get_windows_locale_pattern", _fake)
        assert lf.get_datetime_format("fallback") == "%d/%m/%Y %H:%M"


class TestFallback:
    def test_get_date_format_falls_back_when_windows_detection_fails(self, monkeypatch):
        monkeypatch.setattr(lf, "_get_windows_locale_pattern", lambda lctype: None)
        assert lf.get_date_format("%d/%m/%Y") == "%d/%m/%Y"

    def test_get_time_format_falls_back_when_windows_detection_fails(self, monkeypatch):
        monkeypatch.setattr(lf, "_get_windows_locale_pattern", lambda lctype: None)
        assert lf.get_time_format("%H:%M") == "%H:%M"

    def test_get_datetime_format_falls_back_if_either_half_is_missing(self, monkeypatch):
        def _fake(lctype):
            return "dd/MM/yyyy" if lctype == lf.LOCALE_SSHORTDATE else None
        monkeypatch.setattr(lf, "_get_windows_locale_pattern", _fake)
        assert lf.get_datetime_format("fallback") == "fallback"

    def test_a_raising_pattern_source_never_propagates(self, monkeypatch):
        def _raise(lctype):
            raise OSError("no locale info")
        monkeypatch.setattr(lf, "_get_windows_locale_pattern", _raise)
        assert lf.get_date_format("fallback") == "fallback"
        assert lf.get_time_format("fallback") == "fallback"
        assert lf.get_datetime_format("fallback") == "fallback"


class TestGetWindowsLocalePatternItself:
    def test_missing_kernel32_returns_none(self, monkeypatch):
        class _NoWindll:
            def __getattr__(self, name):
                raise AttributeError(name)
        monkeypatch.setattr(lf.ctypes, "windll", _NoWindll(), raising=False)
        assert lf._get_windows_locale_pattern(lf.LOCALE_SSHORTDATE) is None


class TestGetCountryOrRegionIso2:
    """Regression: this used to read the "Regional format" locale
    (GetLocaleInfoEx(NULL, LOCALE_SISO3166CTRYNAME)) instead of the actual
    "Country or region" setting (GetUserDefaultGeoName) — the two are
    independent Windows settings, and a machine can have an English
    Regional format (it defaults to the install-time UI language) while
    Country or region is set to the user's real location. Reported live:
    Country or region = Bosnia and Herzegovina, but the pairing dialog's
    country selector still defaulted to the United States."""

    def test_uppercases_the_detected_code(self, monkeypatch):
        monkeypatch.setattr(lf, "_get_windows_geo_name", lambda: "ba")
        assert lf.get_country_or_region_iso2() == "BA"

    def test_falls_back_to_none_when_detection_fails(self, monkeypatch):
        monkeypatch.setattr(lf, "_get_windows_geo_name", lambda: None)
        assert lf.get_country_or_region_iso2() is None

    def test_missing_kernel32_returns_none(self, monkeypatch):
        class _NoWindll:
            def __getattr__(self, name):
                raise AttributeError(name)
        monkeypatch.setattr(lf.ctypes, "windll", _NoWindll(), raising=False)
        assert lf._get_windows_geo_name() is None

    def test_a_raising_getter_never_propagates(self, monkeypatch):
        def _raise():
            raise OSError("no geo name")
        monkeypatch.setattr(lf, "_get_windows_geo_name", _raise)
        assert lf.get_country_or_region_iso2() is None


class TestGetSystemUiLanguage:
    def test_returns_the_detected_tag(self, monkeypatch):
        monkeypatch.setattr(lf, "_get_windows_ui_language_raw", lambda: "en-US")
        assert lf.get_system_ui_language() == "en-US"

    def test_falls_back_to_none_when_detection_fails(self, monkeypatch):
        monkeypatch.setattr(lf, "_get_windows_ui_language_raw", lambda: None)
        assert lf.get_system_ui_language() is None

    def test_missing_kernel32_returns_none(self, monkeypatch):
        class _NoWindll:
            def __getattr__(self, name):
                raise AttributeError(name)
        monkeypatch.setattr(lf.ctypes, "windll", _NoWindll(), raising=False)
        assert lf._get_windows_ui_language_raw() is None

    def test_a_raising_getter_never_propagates(self, monkeypatch):
        def _raise():
            raise OSError("no UI languages")
        monkeypatch.setattr(lf, "_get_windows_ui_language_raw", _raise)
        assert lf.get_system_ui_language() is None


@pytest.mark.parametrize("speed, separator, expected", [
    (1.0, ",", "1,0×"), (1.5, ",", "1,5×"), (0.75, ".", "0.8×"), (2, ".", "2.0×"),
])
def test_a_speed_is_read_with_the_locales_decimal_separator(speed, separator, expected):
    class I18n:
        def t(self, key):
            return {"decimal_separator": separator}[key]
    assert lf.speed_text(speed, I18n()) == expected


class _Fmt:
    def t(self, key):
        return {"time_fmt": "%I:%M %p", "date_fmt": "%m/%d/%Y", "datetime_fmt": "%m/%d/%Y %I:%M %p"}[key]


def test_a_regional_format_change_is_picked_up_without_a_restart(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(lf, "_clock", lambda: now[0])
    pattern = {"v": "HH:mm"}
    monkeypatch.setattr(lf, "_get_windows_locale_pattern", lambda lctype: pattern["v"])
    assert lf.get_time_format("x") == "%H:%M"
    pattern["v"] = "h:mm tt"
    assert lf.get_time_format("x") == "%H:%M"            # inside the window: no new read
    now[0] += lf.REGIONAL_FORMAT_TTL_SECONDS + 0.1
    assert lf.get_time_format("x") == "%I:%M %p"         # read again


def _windows(monkeypatch, state, now):
    monkeypatch.setattr(lf, "_clock", lambda: now[0])
    monkeypatch.setattr(lf, "_get_windows_locale_pattern",
                        lambda lctype: state["date" if lctype == lf.LOCALE_SSHORTDATE else "time"])


def test_date_and_time_change_together_and_the_window_is_told_once(monkeypatch):
    now, told = [100.0], []
    state = {"date": "dd/MM/yyyy", "time": "HH:mm"}
    _windows(monkeypatch, state, now)
    lf.watch_regional_format(lambda: told.append(True))
    assert lf.get_datetime_format("x") == "%d/%m/%Y %H:%M"
    now[0] += 60
    lf.get_datetime_format("x")
    assert told == []                                    # read again, the same
    state.update(date="M/d/yyyy", time="h:mm tt")
    now[0] += 60
    # An hour alone is asked for, and the date is new as well from here on.
    assert lf.get_time_format("x") == "%I:%M %p"
    assert lf.get_date_format("x") == "%m/%d/%Y"
    assert told == [True]


def test_a_read_that_fails_keeps_the_last_format(monkeypatch):
    now, told = [100.0], []
    state = {"date": "dd/MM/yyyy", "time": "HH:mm"}
    _windows(monkeypatch, state, now)
    lf.watch_regional_format(lambda: told.append(True))
    lf.get_datetime_format("x")
    state.update(date=None, time=None)
    now[0] += 60
    assert lf.get_datetime_format("x") == "%d/%m/%Y %H:%M" and told == []


def test_a_watcher_that_raises_does_not_lose_the_text(monkeypatch):
    now, state = [100.0], {"date": "dd/MM/yyyy", "time": "HH:mm"}
    _windows(monkeypatch, state, now)
    lf.get_time_format("x")

    def broken():
        raise RuntimeError("closing")
    lf.watch_regional_format(broken)
    state["time"] = "h:mm tt"
    now[0] += 60
    assert lf.get_time_format("x") == "%I:%M %p"


@pytest.mark.parametrize("date, month", [
    ("%d/%m/%Y", "%m/%Y"), ("%m/%d/%Y", "%m/%Y"), ("%Y-%m-%d", "%Y-%m"), ("%d.%m.%Y г.", "%m.%Y г."),
    ("%d. %m. %Y", "%m. %Y"), ("%d-%b-%y", "%m-%Y"), ("%Y年%m月%d日", "%Y年%m月"), ("%d/%m", "%m/%Y"), ("%d %Y %y", "%m/%Y")])
def test_a_month_follows_the_order_of_the_date(date, month):
    assert lf._month_pattern(date) == month


@pytest.mark.parametrize("parts, windows, used", [
    ("time", "HH:mm", "%H:%M"), ("time", "h:mm tt", "%I:%M %p"), ("time", "HH'h'mm", "%Hh%M"),
    # 12 hours without AM/PM would read 17:00 back as five in the morning.
    ("time", "h:mm", "%H:%M (language)"),
    ("date", "M/d/yyyy", "%m/%d/%Y"), ("date", "yyyy-MM-dd", "%Y-%m-%d"), ("date", "dd/MM/yy", "%d/%m/%y"),
    ("date", "dd/MM", "%d/%m/%Y (language)"),
    # Windows takes a field written twice, and strptime raises re.error for it.
    ("date", "dd/MM/yyyy dd", "%d/%m/%Y (language)"), ("time", "HH:mm HH", "%H:%M (language)"),
])
def test_a_typed_field_uses_only_a_format_that_reads_back(monkeypatch, parts, windows, used):
    monkeypatch.setattr(lf, "_get_windows_locale_pattern", lambda lctype: windows)

    def t(key):
        return {"time_fmt": "%H:%M (language)", "date_fmt": "%d/%m/%Y (language)"}[key]
    assert lf.typed_pattern(t, parts) == used


def test_without_a_translator_there_is_still_a_format(monkeypatch):
    monkeypatch.setattr(lf, "_get_windows_locale_pattern", lambda lctype: None)

    def missing(key):
        raise KeyError(key)
    for t in (None, missing, lambda key: key):
        assert lf.regional_pattern(t) == "%d/%m/%Y %H:%M"
        assert lf.typed_pattern(t, "date") == "%d/%m/%Y"


def test_the_cache_holds_a_single_entry(monkeypatch):
    monkeypatch.setattr(lf, "_get_windows_locale_pattern", lambda lctype: "HH:mm")
    for _ in range(50):
        lf.get_time_format("x")
        lf.get_date_format("x")
    assert len(lf._regional) == 1


def test_moment_text_follows_the_regional_pattern_not_the_language(monkeypatch):
    # The app is in English (12-hour fallback) but Windows says 24-hour.
    monkeypatch.setattr(lf, "_get_windows_locale_pattern",
                        lambda lctype: "dd.MM.yyyy" if lctype == lf.LOCALE_SSHORTDATE else "HH:mm")
    import datetime as dt
    ts = dt.datetime(2026, 3, 4, 17, 5).timestamp()
    assert lf.moment_text(ts, _Fmt(), "time") == "17:05"
    assert lf.moment_text(ts, _Fmt(), "date") == "04.03.2026"
    assert lf.moment_text(ts, _Fmt()) == "04.03.2026 17:05"


def test_moment_text_falls_back_to_the_language_format(monkeypatch):
    monkeypatch.setattr(lf, "_get_windows_locale_pattern", lambda lctype: None)
    import datetime as dt
    ts = dt.datetime(2026, 3, 4, 17, 5).timestamp()
    assert lf.moment_text(ts, _Fmt(), "time") == "05:05 PM"


@pytest.mark.parametrize("bad", [None, 0, "", "x", float("nan"), 10**30, -1e30])
def test_moment_text_gives_nothing_for_an_unusable_time(bad):
    assert lf.moment_text(bad, _Fmt()) == ""


def test_moment_text_understands_milliseconds(monkeypatch):
    monkeypatch.setattr(lf, "_get_windows_locale_pattern", lambda lctype: None)
    import datetime as dt
    ts = int(dt.datetime(2026, 3, 4, 17, 5).timestamp())
    assert lf.moment_text(ts * 1000, _Fmt()) == lf.moment_text(ts, _Fmt()) != ""
