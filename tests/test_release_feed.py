"""core/release_feed.py: github.com's own pages as the release source."""

import pytest

from core import release_feed as feed

REPO = "gabrielhhaber/WinZapp_Python"


def test_stable_tag_comes_from_the_latest_redirect():
    url = f"https://github.com/{REPO}/releases/tag/v3.0.1.0"
    assert feed.stable_tag_from_location(url) == "v3.0.1.0"
    assert feed.stable_tag_from_location(url + "/") == "v3.0.1.0"
    assert feed.stable_tag_from_location(f"https://github.com/{REPO}/releases") == ""
    assert feed.stable_tag_from_location("") == ""


def test_asset_url_is_the_download_link():
    assert feed.asset_url(REPO, "v3.0.1.0", "WinZapp.zip") == (
        f"https://github.com/{REPO}/releases/download/v3.0.1.0/WinZapp.zip")


def test_html_to_text_gives_list_lines():
    html = "<h2>What's Changed</h2><ul><li>Fix &amp; more</li><li>Second</li></ul><p>Done</p>"
    assert feed.html_to_text(html).splitlines() == ["What's Changed", "- Fix & more", "- Second", "Done"]


def test_parse_atom_reads_tags_titles_and_notes():
    xml = (
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        f'<entry><link rel="alternate" href="https://github.com/{REPO}/releases/tag/v3.1.0.6088alpha"/>'
        '<title>Alpha 6088</title><content type="html">&lt;li&gt;one&lt;/li&gt;</content></entry>'
        '<entry><title>no link</title></entry></feed>')
    releases = feed.parse_atom(xml, REPO)
    assert releases == [{"tag_name": "v3.1.0.6088alpha", "name": "Alpha 6088",
                         "draft": False, "body": "- one", "assets": []}]


@pytest.mark.parametrize("bad", ["", "<html>", "<!DOCTYPE x><feed/>",
                                 '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'])
def test_parse_atom_rejects_what_is_not_a_feed(bad):
    with pytest.raises(ValueError):
        feed.parse_atom(bad, REPO)


def test_with_assets_lists_only_existing_files():
    out = feed.with_assets({"tag_name": "v1.0.0.0"}, REPO, {"WinZapp.zip"})
    assert out["assets"] == [{"name": "WinZapp.zip",
                              "browser_download_url": feed.asset_url(REPO, "v1.0.0.0", "WinZapp.zip")}]
