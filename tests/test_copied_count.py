"""The announcement after several text messages are copied.

The sentences come from the real PO catalogs, so a wrong plural form in any
language fails here. The copy action itself runs on a stub.
"""

import functools
import json
import types
from pathlib import Path

import polib
import pytest

from core.copied_count import copied_messages_text
from core.spoken_duration import plural_category
from ui.conversation_panel import bulk_messages
from ui.conversation_panel.bulk_messages import BulkMessagesMixin

ROOT = Path(__file__).resolve().parents[1]
LOCALES = list(json.loads((ROOT / "client/languages/language_map.json").read_text(encoding="utf-8")))


@functools.lru_cache(maxsize=None)
def _table(locale):
    po = polib.pofile(str(ROOT / "translations" / locale / "LC_MESSAGES" / "winzapp.po"))
    return {e.msgctxt: e.msgstr for e in po if e.msgctxt and not e.obsolete}


def _say(locale, count):
    return copied_messages_text(count, _table(locale).__getitem__, locale)


COUNTS = (2, 3, 4, 5, 11, 12, 14, 15, 21, 22, 24, 25, 101, 111, 112, 917)


def test_english_says_the_exact_number():
    assert [_say("en-US", n) for n in (2, 3, 15, 917)] == [
        "2 messages copied.", "3 messages copied.", "15 messages copied.",
        "917 messages copied."]


def test_one_message_keeps_the_existing_announcement():
    for locale in LOCALES:
        assert _say(locale, 1) == _table(locale)["messages_copied_bulk"]


@pytest.mark.parametrize("locale", LOCALES)
def test_every_count_gets_a_sentence_with_its_number(locale):
    for n in COUNTS:
        text = _say(locale, n)
        assert str(n) in text or locale == "ar", (locale, n, text)
        assert "{" not in text and text.strip()


@pytest.mark.parametrize("locale", LOCALES)
def test_every_plural_category_has_a_sentence_with_the_number_in_every_catalog(locale):
    for category in ("one", "two", "few", "many", "other"):
        assert "{count}" in _table(locale)[f"messages_copied_count_{category}"]


def test_polish_forms():
    assert {n: _say("pl", n) for n in (2, 5, 12, 22, 112, 917)} == {
        2: "Skopiowano 2 wiadomości.", 5: "Skopiowano 5 wiadomości.",
        12: "Skopiowano 12 wiadomości.", 22: "Skopiowano 22 wiadomości.",
        112: "Skopiowano 112 wiadomości.", 917: "Skopiowano 917 wiadomości."}


def test_czech_and_romanian_forms():
    assert [_say("cs", n) for n in (2, 4, 5, 21)] == [
        "2 zprávy zkopírovány.", "4 zprávy zkopírovány.", "5 zpráv zkopírováno.",
        "21 zpráv zkopírováno."]
    assert [_say("ro", n) for n in (2, 19, 20, 101)] == [
        "2 mesaje copiate.", "19 mesaje copiate.", "20 de mesaje copiate.",
        "101 de mesaje copiate."]


def test_arabic_uses_a_form_per_number_range():
    assert [plural_category("ar", n) for n in (2, 3, 10, 11, 99, 100, 917)] == [
        "two", "few", "few", "many", "many", "other", "many"]
    assert "3 " in _say("ar", 3) and "11 " in _say("ar", 11)


def test_slavic_categories_follow_cldr_for_the_languages_the_app_could_add():
    base = {1: "one", 2: "few", 3: "few", 4: "few", 21: "one", 22: "few", 24: "few",
            101: "one"}
    rest = (5, 11, 12, 14, 15, 25, 111, 112, 917)
    for language, others in (("ru", "many"), ("uk", "many"), ("bs", "other"),
                             ("hr", "other"), ("sr", "other"), ("bs-BA", "other")):
        expected = {**base, **{n: others for n in rest}}
        assert {n: plural_category(language, n) for n in expected} == expected, language


def test_the_other_languages_keep_their_categories():
    assert [plural_category("pl", n) for n in (1, 2, 5, 12, 22, 25)] == [
        "one", "few", "many", "many", "few", "many"]
    assert [plural_category("en", n) for n in (1, 2)] == ["one", "other"]
    assert [plural_category("cs", n) for n in (1, 3, 5)] == ["one", "few", "other"]


def test_bosnian_style_sentences_pick_the_right_form_with_a_custom_catalog():
    table = {"messages_copied_bulk": "Poruke kopirane.",
             "messages_copied_count_one": "{count} poruka kopirana.",
             "messages_copied_count_few": "{count} poruke kopirane.",
             "messages_copied_count_other": "{count} poruka kopirano."}
    said = {n: copied_messages_text(n, table.__getitem__, "bs") for n in (2, 3, 5, 11, 21, 22, 917)}
    assert said == {2: "2 poruke kopirane.", 3: "3 poruke kopirane.", 5: "5 poruka kopirano.",
                    11: "11 poruka kopirano.", 21: "21 poruka kopirana.",
                    22: "22 poruke kopirane.", 917: "917 poruka kopirano."}


class _Output:
    def __init__(self):
        self.said = []

    def __call__(self, text, interrupt=False):
        self.said.append(text)


def _panel(count, monkeypatch, copy_ok=True, language="en-US"):
    msgs = [{"key": {"id": str(i)}, "text": f"m{i}", "messageType": "conversation"} for i in range(count)]
    out = _Output()
    table = _table(language)
    i18n = types.SimpleNamespace(t=lambda k: table.get(k, "%Y"), language=language)
    copied = []

    def _copy(text):
        if not copy_ok:
            raise RuntimeError("clipboard busy")
        copied.append(text)

    monkeypatch.setattr(bulk_messages.pyperclip, "copy", _copy)
    panel = types.SimpleNamespace(
        selected_messages={m["key"]["id"] for m in msgs}, _sorted_messages=msgs,
        main_window=types.SimpleNamespace(settings={}, i18n=i18n, output=out),
        _is_separator=lambda m: False, _message_text_with_names=lambda m: m["text"],
        _sender_label=lambda m: "Ana", _extract_timestamp=lambda m: 0,
        _refresh_message_rows_by_ids=lambda ids: None)
    return panel, out, copied


def test_copying_several_text_messages_announces_the_count_once(monkeypatch):
    panel, out, copied = _panel(3, monkeypatch)
    BulkMessagesMixin._on_mass_copy_messages(panel, None)
    assert out.said == ["3 messages copied."]
    assert len(copied) == 1 and copied[0].count("\n") == 2


def test_one_message_keeps_its_announcement(monkeypatch):
    panel, out, _ = _panel(1, monkeypatch)
    BulkMessagesMixin._on_mass_copy_messages(panel, None)
    assert out.said == [_table("en-US")["messages_copied_bulk"]]


def test_only_messages_that_were_really_copied_are_counted(monkeypatch):
    panel, out, copied = _panel(4, monkeypatch)
    panel._message_text_with_names = lambda m: "" if m["key"]["id"] in ("0", "1") else m["text"]
    BulkMessagesMixin._on_mass_copy_messages(panel, None)
    assert out.said == ["2 messages copied."] and copied[0].count("\n") == 1


def test_a_failed_copy_announces_the_error_and_no_count(monkeypatch):
    panel, out, _ = _panel(3, monkeypatch, copy_ok=False)
    BulkMessagesMixin._on_mass_copy_messages(panel, None)
    assert out.said == [_table("en-US")["msg_copy_error"]]
    assert panel.selected_messages                      # the selection stays for a retry


def test_the_portuguese_announcement_counts_in_portuguese(monkeypatch):
    panel, out, _ = _panel(5, monkeypatch, language="pt-BR")
    BulkMessagesMixin._on_mass_copy_messages(panel, None)
    assert out.said == ["5 mensagens copiadas."]


def test_a_message_with_several_lines_of_text_counts_once(monkeypatch):
    panel, out, copied = _panel(2, monkeypatch)
    panel._message_text_with_names = lambda m: "line one\nline two\nline three"
    BulkMessagesMixin._on_mass_copy_messages(panel, None)
    assert out.said == ["2 messages copied."]            # two messages, six lines of text
    assert copied[0].count("\n") >= 5


def test_one_message_with_several_lines_keeps_the_single_announcement(monkeypatch):
    panel, out, _ = _panel(1, monkeypatch)
    panel._message_text_with_names = lambda m: "line one\nline two"
    BulkMessagesMixin._on_mass_copy_messages(panel, None)
    assert out.said == [_table("en-US")["messages_copied_bulk"]]
