"""Fix the Windows Regional format for a test.

Every date and clock time people read comes from core/locale_format.py, which
asks the machine the tests run on: without this a runner set to 12 hours writes
"02:29 PM" where another writes "14:29"."""

from core import locale_format


def pin_regional_format(monkeypatch, date=None, time=None):
    """strftime patterns, as already read from Windows. None is "Windows does not
    say", so the language file's own format is used."""
    monkeypatch.setattr(locale_format, "_windows_date_strftime", lambda: date)
    monkeypatch.setattr(locale_format, "_windows_time_strftime", lambda: time)
