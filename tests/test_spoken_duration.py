"""The playback slider's accessible value: a full, localized, correctly
agreeing sentence ("1 minute and 40 seconds of 2 minutes and 29 seconds").

The strings come from the real PO catalogs, so a wrong plural form in any
language fails here. The panel method is exercised on a stub.
"""

import functools
import json
from pathlib import Path

import polib
import pytest

from core.spoken_duration import plural_category, spoken_duration, spoken_progress

ROOT = Path(__file__).resolve().parents[1]
LOCALES = list(json.loads((ROOT / "client/languages/language_map.json").read_text(encoding="utf-8")))


@functools.lru_cache(maxsize=None)
def _translator(locale):
    po = polib.pofile(str(ROOT / "translations" / locale / "LC_MESSAGES" / "winzapp.po"))
    table = {e.msgctxt: e.msgstr for e in po if e.msgctxt and not e.obsolete}
    return table.__getitem__


def _d(locale, seconds):
    return spoken_duration(seconds, _translator(locale), locale)


def _p(locale, current, total):
    return spoken_progress(current, total, _translator(locale), locale)


# The examples from the request, in the three Portuguese/English forms.
EXAMPLES = [
    ((100, 149), "1 minute and 40 seconds of 2 minutes and 29 seconds"),
    ((4, 10), "4 seconds of 10 seconds"),
    ((300, 3859), "5 minutes of 1 hour, 4 minutes and 19 seconds"),
    ((301, 560), "5 minutes and 1 second of 9 minutes and 20 seconds"),
    ((61, 199), "1 minute and 1 second of 3 minutes and 19 seconds"),
]


@pytest.mark.parametrize("args, expected", EXAMPLES)
def test_english_examples(args, expected):
    assert _p("en-US", *args) == expected


def test_portuguese_examples():
    assert _p("pt-BR", 100, 149) == "1 minuto e 40 segundos de 2 minutos e 29 segundos"
    assert _p("pt-BR", 300, 3859) == "5 minutos de 1 hora, 4 minutos e 19 segundos"
    assert _p("pt-PT", 61, 199) == "1 minuto e 1 segundo de 3 minutos e 19 segundos"


def test_zero_parts_are_omitted():
    assert _d("en-US", 3600) == "1 hour"
    assert _d("en-US", 3605) == "1 hour and 5 seconds"
    assert _d("en-US", 3660) == "1 hour and 1 minute"
    assert _d("en-US", 120) == "2 minutes"


def test_zero_and_unknown():
    assert _d("en-US", 0) == "0 seconds"
    assert _d("pt-BR", 0) == "0 segundos"
    assert _d("en-US", None) == ""
    assert _d("en-US", -3) == ""
    assert _p("en-US", 5, 0) == ""
    assert _p("en-US", 5, None) == ""


def test_current_is_clamped_to_the_total():
    assert _p("en-US", 99, 10) == "10 seconds of 10 seconds"
    assert _p("en-US", -4, 10) == "0 seconds of 10 seconds"


def test_polish_agreement():
    assert _d("pl", 1) == "1 sekunda"
    assert _d("pl", 2) == "2 sekundy"
    assert _d("pl", 5) == "5 sekund"
    assert _d("pl", 12) == "12 sekund"
    assert _d("pl", 22) == "22 sekundy"
    assert _d("pl", 3600 + 120 + 25) == "1 godzina, 2 minuty i 25 sekund"
    assert _p("pl", 100, 149) == "1 minuta i 40 sekund, łącznie 2 minuty i 29 sekund"


def test_czech_agreement():
    assert _d("cs", 61) == "1 minuta a 1 sekunda"
    assert _d("cs", 183) == "3 minuty a 3 sekundy"
    assert _d("cs", 300) == "5 minut"


def test_romanian_agreement():
    assert _d("ro", 1) == "1 secundă"
    assert _d("ro", 2) == "2 secunde"
    assert _d("ro", 19) == "19 secunde"
    assert _d("ro", 20) == "20 de secunde"
    assert _d("ro", 3600 * 2) == "2 ore"
    assert _d("ro", 3600 * 20) == "20 de ore"


def test_arabic_agreement_and_order():
    assert _d("ar", 1) == "1 ثانية"
    assert _d("ar", 2) == "2 ثانيتين"
    assert _d("ar", 5) == "5 ثوانٍ"
    assert _d("ar", 11) == "11 ثانية"
    assert _d("ar", 130) == "2 دقيقتين و10 ثوانٍ"
    assert _p("ar", 4, 10) == "4 ثوانٍ من 10 ثوانٍ"


def test_progress_connectors():
    assert _p("cs", 300, 3859) == "5 minut, celkem 1 hodina, 4 minuty a 19 sekund"
    assert _p("tr-TR", 100, 149) == "1 dakika ve 40 saniye, toplam 2 dakika ve 29 saniye"
    assert _p("pl", 5, 18005) == "5 sekund, łącznie 5 godzin i 5 sekund"
    assert _p("ro", 20, 72000) == "20 de secunde din 20 de ore"


def test_other_languages_basic_forms():
    assert _p("es-ES", 61, 199) == "1 minuto y 1 segundo de 3 minutos y 19 segundos"
    assert _p("it", 61, 199) == "1 minuto e 1 secondo di 3 minuti e 19 secondi"
    assert _d("tr-TR", 61) == "1 dakika ve 1 saniye"


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("seconds", range(0, 130))
def test_every_locale_builds_a_sentence_without_placeholders(locale, seconds):
    text = _d(locale, seconds)
    assert text and "{" not in text and "}" not in text
    assert str(seconds % 60 or seconds // 60) in text or seconds == 0


@pytest.mark.parametrize("locale", LOCALES)
def test_every_locale_handles_hours(locale):
    text = _d(locale, 2 * 3600 + 5 * 60 + 7)
    assert "{" not in text and text.count("2") >= 1 and "5" in text and "7" in text


def test_plural_categories():
    assert [plural_category("pl", n) for n in (1, 2, 5, 12, 22, 25)] == [
        "one", "few", "many", "many", "few", "many"]
    assert [plural_category("ar", n) for n in (1, 2, 3, 10, 11, 99, 100)] == [
        "one", "two", "few", "few", "many", "many", "other"]
    assert [plural_category("ro", n) for n in (0, 1, 2, 19, 20, 101)] == [
        "few", "one", "few", "few", "other", "other"]
    assert plural_category("pt-BR", 0) == plural_category("pt-PT", 0) == "other"


def test_panel_audio_progress_spoken_on_a_stub():
    pytest.importorskip("wx")
    from ui.conversation_panel.audio_playback import AudioPlaybackMixin as M

    class Ctrl:
        def get_position(self): return 500
        def get_length(self): return 1000

    class I18n:
        language = "en-US"
        t = staticmethod(_translator("en-US"))

    class Stub:
        _current_video_msg_id = None
        _audio_stream = Ctrl()
        _audio_tempo_ctrl = None
        _audio_stream_duration = 200
        main_window = type("MW", (), {"i18n": I18n()})()
        audio_progress_seconds = M.audio_progress_seconds

    assert M.audio_progress_spoken(Stub()) == "1 minute and 40 seconds of 3 minutes and 20 seconds"
    Stub._audio_stream = None
    assert M.audio_progress_spoken(Stub()) == ""
