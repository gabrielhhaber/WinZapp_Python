"""The messages and the usage guide send people to Settings pages that exist.

The Settings pages were reorganized (issue 1203) and dozens of texts kept
naming the old places. A path is written "Settings > Page" or
"Settings > Interface > Button"; each step has to be a name the window shows
now, read from the same language's catalog. Only paths written with ">" or
"→" are read: write them that way ("Settings, there is..." is prose).

It checks that the page exists, not that the option is on it: a text that sends
people to a real page without the option passes, so read it against the window.
"""
import html
import re
from pathlib import Path

import pytest

from tests.locales import load_strings, registered_locale_codes

ROOT = Path(__file__).resolve().parents[1]
LOCALES = registered_locale_codes()
#: The word each language opens such a path with.
SETTINGS_WORD = {
    "en-US": "Settings", "pt-BR": "Configurações", "pt-PT": "Definições",
    "es-ES": "(?:Configuración|Ajustes)", "it": "Impostazioni", "ro": "Setări",
    "tr-TR": "Ayarlar", "cs": "Nastavení", "ar": "الإعدادات", "pl": "Ustawienia(?:ch)?",
}
#: tab_* keys that are a button, a group or an old window, not a category.
NOT_PAGES = {
    "tab_audio_devices", "tab_audio_playback", "tab_profile_backup",
    "tab_reactions", "tab_shortcuts", "tab_speech_content",
}
#: The Interface page's old name; in most languages it starts with the new one.
OLD_INTERFACE = {
    "en-US": "user interface", "pt-BR": "interface do usuário",
    "pt-PT": "interface do utilizador", "es-ES": "interfaz de usuario",
    "ro": "interfață (?:cu )?utilizator", "tr-TR": "kullanıcı arayüzü",
}
#: What the Interface page itself holds: its buttons, lists and fields.
INTERFACE_KEYS = (
    "tab_reactions", "ui_selection_button", "tab_shortcuts", "visible_buttons_open",
    "status_bar_button", "ui_copy_format_button", "customization_confirmations",
    "ui_font_scale_label", "ui_appearance_label", "ui_visual_layout",
)


def plain(label: str) -> str:
    """A label as a text quotes it: no Alt letter, colon or ellipsis."""
    label = re.sub(r" ?\(&.\)", "", label).replace("&", "")
    return label.strip().rstrip(":….").strip().lower()


def wrong_paths(locale: str, table: dict, text: str) -> list[str]:
    pages = {plain(value) for key, value in table.items()
             if key.startswith("tab_") and key not in NOT_PAGES}
    # "Online AI" is said for "Online AI: Transcriptions and Descriptions".
    pages |= {page.split(":")[0] for page in pages}
    interface = plain(table["tab_ui"])
    parts = tuple(plain(table[key]) for key in INTERFACE_KEYS)
    # "Windows Settings > Apps" is another program's window.
    step = re.compile(rf"(?<!Windows ){SETTINGS_WORD[locale]}\s*[>→]\s*[\"“„«]?(.{{0,80}})")
    wrong = []
    for match in step.finditer(text):
        rest = match.group(1).lower()
        old = locale in OLD_INTERFACE and re.match(OLD_INTERFACE[locale], rest)
        if old or not rest.startswith(tuple(pages)):
            wrong.append(match.group(0))
            continue
        inner = re.match(rf"{re.escape(interface)}\s*[>→]\s*[\"“„«]?(.*)", rest)
        if inner and not inner.group(1).startswith(parts):
            wrong.append(match.group(0))
    return wrong


@pytest.mark.parametrize("locale", LOCALES)
def test_messages_name_pages_that_exist(locale):
    table = load_strings(locale)
    found = {key: wrong_paths(locale, table, value) for key, value in table.items()
             if isinstance(value, str)}
    assert {key: paths for key, paths in found.items() if paths} == {}


@pytest.mark.parametrize("locale", LOCALES)
def test_the_guide_names_pages_that_exist(locale):
    table = load_strings(locale)
    found, checked = {}, 0
    for path in sorted((ROOT / "docs/user-guide/sections" / locale).glob("[0-9]*.html")):
        # 99 is the history: it keeps the names of its time.
        if path.name.startswith("99-"):
            continue
        text = html.unescape(path.read_text(encoding="utf-8"))
        checked += len(re.findall(rf"{SETTINGS_WORD[locale]}\s*[>→]", text))
        if wrong := wrong_paths(locale, table, text):
            found[path.name] = wrong
    assert found == {}
    assert checked > 50  # the word above is still how this guide writes a path


def test_a_page_and_a_button_that_are_gone_are_caught():
    table = load_strings("en-US")
    for text in ("Settings > User Interface", "Settings > Interface > Messages", "Settings → Shortcuts",
                 "Settings > Keyboard shortcuts", "Settings > Reactions"):
        assert wrong_paths("en-US", table, text), text
    portuguese = load_strings("pt-BR")
    assert wrong_paths("pt-BR", portuguese, "Configurações > Interface do usuário")
    for text in ("Settings > Interface > Keyboard shortcuts", "Settings > Online AI", "Windows Settings > Apps"):
        assert not wrong_paths("en-US", table, text), text
