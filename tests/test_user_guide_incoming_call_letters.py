"""The Alt letters the guide gives for the incoming call window are those of its buttons.

They come from the `&` of each locale's button labels, and were once copied from another
locale: in Romanian the letter given for rejecting a call answered it.
"""

import json
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
LOCALES = list(json.loads((ROOT / "client/languages/language_map.json").read_text(encoding="utf-8")))
# in the order in which the guide names them
BUTTONS = ("answer", "answer_with_video", "answer_without_video", "reject", "silence", "close")


def _button_letters(locale):
    catalog = (ROOT / "translations" / locale / "LC_MESSAGES/winzapp.po").read_text(encoding="utf-8")
    letters = []
    for button in BUTTONS:
        label = re.search(rf'msgctxt "incoming_call_{button}_button"\nmsgid ".*"\nmsgstr "(.*)"', catalog)[1]
        letters.append(label[label.index("&") + 1].upper())
    return list(dict.fromkeys(letters))


def _window_paragraph(locale):
    section, = (ROOT / "docs/user-guide/sections" / locale).glob("09-*.html")
    lines = section.read_text(encoding="utf-8").splitlines()
    heading = [number for number, line in enumerate(lines) if line.startswith("<h3>")][3]
    return lines[heading + 1]


@pytest.mark.parametrize("locale", LOCALES)
def test_the_guide_names_the_letters_of_the_buttons(locale):
    paragraph = _window_paragraph(locale)
    assert "Alt" in paragraph
    named = re.findall(r"Alt\+(\w)\b", paragraph)
    # a locale may only say that the letter is the underlined one
    assert not named or named == _button_letters(locale)
