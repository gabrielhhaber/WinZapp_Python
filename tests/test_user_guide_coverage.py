"""The usage guide must keep up with the changelog.

Every commit on main becomes an alpha, and the alpha workflow runs the whole
suite first, so this test is what makes updating the guide a prerequisite of
a complete alpha. How to fix a failure: docs/user-guide/PROCESS.md.
"""

import re
import shutil
import sys
from pathlib import Path

import pytest

from tests.locales import registered_locale_codes

GUIDE_DIR = Path(__file__).resolve().parents[1] / "docs" / "user-guide"
REPO = GUIDE_DIR.parents[1]

sys.path.insert(0, str(GUIDE_DIR))
import verify_guide  # noqa: E402


@pytest.fixture(autouse=True)
def _quiet(capsys):
    yield
    capsys.readouterr()


def test_every_changelog_item_of_the_current_version_is_in_the_guide():
    missing = verify_guide.itens_sem_registro(REPO)
    assert not missing, (
        "The changelog has items the usage guide does not cover yet. Describe "
        "each one in docs/user-guide/sections/<every language>/, then run "
        "`python docs/user-guide/verify_guide.py . --registrar` and "
        "`python docs/user-guide/generate_guide.py .`:\n  - " + "\n  - ".join(missing)
    )


def test_the_shipped_guides_are_what_the_generator_produces():
    stale = verify_guide.guias_desatualizados(REPO)
    assert not stale, (
        f"client/data/help_guide is out of date for {stale}. "
        "Run `python docs/user-guide/generate_guide.py .` and commit the result."
    )


def test_all_languages_have_the_same_sections():
    assert verify_guide.divergencias_entre_idiomas() == []


@pytest.mark.parametrize("locale", sorted(registered_locale_codes()))
def test_no_table_row_is_outside_its_table(locale):
    """A browser drops the tags of such a row and leaves loose text, so a
    screen reader finds no table there: rows added after the last </table>."""
    for section in (GUIDE_DIR / "sections" / locale).glob("[0-9]*.html"):
        inside = 0
        for tag in re.findall(r"<(/?table|tr)\b", section.read_text(encoding="utf-8")):
            inside += {"table": 1, "/table": -1}.get(tag, 0)
            assert tag != "tr" or inside > 0, section.name


def _titles(locale):
    """{section number: its title, without the emoji}"""
    titles = {}
    for section in (GUIDE_DIR / "sections" / locale).glob("[0-9]*.html"):
        first = section.read_text(encoding="utf-8").splitlines()[0]
        titles[section.name[:2]] = first.removeprefix("<!--nav: ").removesuffix("-->").split(" ", 1)[1]
    return titles


@pytest.mark.parametrize("locale", sorted(set(registered_locale_codes()) - {"en-US"}))
def test_no_section_title_is_left_in_english(locale):
    """They are the guide's contents list and headings; the Italian guide had its
    text translated and twenty titles left behind."""
    english, titles = _titles("en-US"), _titles(locale)
    same = {number for number, title in titles.items() if title == english[number]}
    assert titles.keys() == english.keys()
    assert same <= {"08"}                   # "Status" is the word in some languages


def test_every_registered_language_goes_through_the_guide_checks():
    assert set(verify_guide.generate_guide.IDIOMAS) == set(registered_locale_codes())


def test_a_subtitle_missing_from_the_arabic_guide_is_reported(tmp_path, monkeypatch):
    for locale in ("pt-BR", "ar"):
        shutil.copytree(GUIDE_DIR / "sections" / locale, tmp_path / "sections" / locale)
    section = next((tmp_path / "sections" / "ar").glob("13-*.html"))
    section.write_text(
        section.read_text(encoding="utf-8").replace("<h3>", "<h4>", 1), encoding="utf-8"
    )
    monkeypatch.setattr(verify_guide, "AQUI", tmp_path)
    monkeypatch.setattr(verify_guide.generate_guide, "IDIOMAS", ["pt-BR", "ar"])

    assert any(
        found.startswith("ar/13-*")
        for found in verify_guide.divergencias_entre_idiomas()
    )
