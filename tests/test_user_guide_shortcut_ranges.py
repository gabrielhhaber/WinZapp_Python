"""Keep translated shortcut ranges correct without changing other locales."""

import importlib.util
import json
from pathlib import Path

from core.keyboard_shortcuts import action_text, default_binding
from core.shortcut_catalog import SHORTCUTS


GUIDE_DIR = Path(__file__).resolve().parents[1] / "docs" / "user-guide"
_spec = importlib.util.spec_from_file_location("guide_shortcut_ranges", GUIDE_DIR / "generate_shortcuts.py")
_guide = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_guide)


def test_polish_account_range_uses_the_guide_translation():
    labels = json.loads((GUIDE_DIR / "i18n" / "pl.json").read_text(encoding="utf-8"))
    rows = [(f"Ctrl+Alt+{n}", f"Przełącz na konto ({n})") for n in range(1, 10)]
    assert _guide.juntar_numerados(rows, labels["number_range"]) == [
        ("Ctrl+Alt+1 do 9", "Przełącz na konto")
    ]


def test_unconfigured_locale_retains_the_existing_range_format():
    rows = [(f"Ctrl+{n}", f"Bookmark ({n})") for n in range(10)]
    assert _guide.juntar_numerados(rows) == [("Ctrl+0 a 9", "Bookmark")]


def test_nonconsecutive_digits_are_listed_without_implying_missing_shortcuts():
    rows = [("Ctrl+1", "Zakładka (1)"), ("Ctrl+3", "Zakładka (3)")]
    assert _guide.juntar_numerados(rows, "{first} do {last}") == [
        ("Ctrl+1, 3", "Zakładka")
    ]


def test_grouping_keeps_unrelated_rows_and_a_single_numbered_action():
    rows = [
        ("F1", "Pomoc"),
        ("Ctrl+1", "Zakładka (1)"),
        ("Esc", "Zamknij"),
        ("Ctrl+2", "Zakładka (2)"),
        ("Alt+7", "Panel (7)"),
    ]
    assert _guide.juntar_numerados(rows, "{first} do {last}") == [
        ("F1", "Pomoc"),
        ("Ctrl+1 do 2", "Zakładka"),
        ("Esc", "Zamknij"),
        ("Alt+7", "Panel (7)"),
    ]


def test_polish_shortcut_descriptions_preserve_control_labels_and_mnemonics():
    catalog = GUIDE_DIR.parents[1] / "translations/pl/LC_MESSAGES/winzapp.po"
    translate = _guide.carregar_po(catalog).__getitem__
    by_id = {shortcut.id: shortcut for shortcut in SHORTCUTS}

    archive = by_id["chats.ID_ARCHIVE_LIST"]
    assert translate(archive.label) == "Zarchiwizuj czat"
    assert action_text(archive, translate) == "Archiwizuje czat"

    messages = by_id["navigation.messages"]
    assert translate(messages.label) == "&Wiadomości"
    assert action_text(messages, translate) == "Przenosi fokus na listę wiadomości"
    assert default_binding(messages, translate) == (1, ord("W"))

    assert action_text(by_id["links.open"], translate) == "Otwiera wybrany link"
    assert action_text(by_id["mention.open"], translate) == "Otwiera wybraną wzmiankę"
    assert action_text(by_id["messages.ID_JUMP_MEDIA_NEXT"], translate) == (
        "przechodzi do następnej wiadomości ze zdjęciem, filmem lub naklejką"
    )


def test_shortcut_descriptions_are_available_in_every_catalog():
    root = GUIDE_DIR.parents[1]
    languages = json.loads((root / "client/languages/language_map.json").read_text(encoding="utf-8"))
    for locale in languages:
        catalog = root / "translations" / locale / "LC_MESSAGES/winzapp.po"
        translate = _guide.carregar_po(catalog).__getitem__
        for shortcut in SHORTCUTS:
            assert action_text(shortcut, translate), (locale, shortcut.id)
