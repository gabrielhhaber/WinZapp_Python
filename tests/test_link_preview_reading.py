"""core.link_preview_reading — position and verbosity of a link preview (issue 1161)."""

import pytest

from core.link_preview_reading import (
    STYLES,
    STYLE_LABEL_KEYS,
    format_link_preview,
    link_domain,
    style_at,
    style_index,
)
from core.utils import DEFAULT_SETTINGS, link_preview_text

URL = "https://www.example.com/a/b?x=1"
EXT = {"title": "Example title", "description": "Example description"}


class _MainWindow:
    def __init__(self, **ui):
        self.settings = {"user_interface": ui}


def test_detailed_before_is_the_default_and_adds_the_domain():
    assert format_link_preview(EXT, URL, "before", "detailed") == (
        f"Example title. example.com. Example description. {URL}"
    )


def test_brief_keeps_only_title_and_domain():
    assert format_link_preview(EXT, URL, "before", "brief") == (
        f"Example title. example.com. {URL}"
    )


def test_after_puts_the_preview_behind_the_text():
    assert format_link_preview(EXT, f"look {URL}", "after", "brief") == (
        f"look {URL}. Example title. example.com"
    )


def test_unknown_values_fall_back_to_before_and_detailed():
    assert format_link_preview(EXT, URL, "sideways", "verbose") == format_link_preview(
        EXT, URL, "before", "detailed")


def test_text_is_returned_untouched_without_title_or_description():
    assert format_link_preview({"matchedText": URL}, URL, "before", "detailed") == URL
    assert format_link_preview({"title": "  "}, URL, "before", "brief") == URL


def test_an_empty_text_gives_just_the_preview():
    ext = {"title": "T", "description": "D", "canonicalUrl": URL}
    assert format_link_preview(ext, "", "after", "detailed") == "T. example.com. D"


def test_repeated_information_is_dropped():
    # Description equal to the title, title already in the text, domain in the title.
    ext = {"title": "example.com home", "description": "Example.com Home"}
    assert format_link_preview(ext, URL, "before", "detailed") == f"example.com home. {URL}"
    ext = {"title": "Same", "description": "More"}
    assert format_link_preview(ext, f"Same {URL}", "before", "detailed") == (
        f"example.com. More. Same {URL}")


def test_link_domain_sources():
    assert link_domain({}, f"see {URL}") == "example.com"
    assert link_domain({"canonicalUrl": "http://news.example.org/x"}, "no link") == (
        "news.example.org")
    assert link_domain({"matchedText": "https://a.test"}, "") == "a.test"
    assert link_domain({}, "plain") == ""


def test_the_drop_down_rows_round_trip():
    assert len(STYLES) == len(STYLE_LABEL_KEYS) == 4
    for index, (position, verbosity) in enumerate(STYLES):
        assert style_index(position, verbosity) == index
        assert style_at(index) == (position, verbosity)
    assert style_index(None, None) == 0
    assert style_at(-1) == STYLES[0]


@pytest.mark.parametrize("ui, expected", [
    ({}, f"Example title. example.com. Example description. {URL}"),
    ({"link_preview_verbosity": "brief"}, f"Example title. example.com. {URL}"),
    ({"link_preview_position": "after"},
     f"{URL}. Example title. example.com. Example description"),
])
def test_link_preview_text_reads_the_two_settings(ui, expected):
    assert link_preview_text(EXT, URL, _MainWindow(show_link_previews=True, **ui)) == expected


def test_disabling_previews_keeps_the_url_in_the_text():
    mw = _MainWindow(show_link_previews=False, link_preview_position="after")
    assert link_preview_text(EXT, URL, mw) == URL


def test_the_settings_have_defaults_that_keep_the_old_order():
    ui = DEFAULT_SETTINGS["user_interface"]
    assert ui["link_preview_position"] == "before"
    assert ui["link_preview_verbosity"] == "detailed"
