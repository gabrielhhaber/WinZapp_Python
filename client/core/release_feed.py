"""Read GitHub releases without the REST API.

`api.github.com` allows an unauthenticated address 60 requests an hour, and a
shared address (a mobile carrier's NAT, a building) spends it for everyone
behind it: users then got "rate limit exceeded" and could not update. The
ordinary github.com pages carry no such limit, so the update check reads those:

- `/releases/latest` answers with a redirect to the newest STABLE release's tag
  page (`stable_tag_from_location`);
- `/releases.atom` lists the newest releases, alphas included (`parse_atom`);
- a release's files sit at the predictable `/releases/download/<tag>/<name>`
  (`asset_url`).

This module is pure: the network lives in `UpdateChecker`.
"""

import html
import re
import xml.etree.ElementTree as ET
from urllib.parse import unquote

ATOM_NS = "{http://www.w3.org/2005/Atom}"
ZIP_NAME = "WinZapp.zip"
SHA256SUMS_NAME = "SHA256SUMS.txt"
# The files of a release the updater reads, in the order they are probed. Only
# the ZIP is required; the checksums and the signature are legitimately absent
# from old releases (see updater._verify_sha256sums).
ASSET_NAMES = (ZIP_NAME, SHA256SUMS_NAME, "SHA256SUMS.txt.sig")

_TAG_PAGE = re.compile(r"/releases/tag/(?P<tag>[^/?#]+)$")


def releases_url(repo: str, tail: str) -> str:
    return f"https://github.com/{repo}/releases{tail}"


def asset_url(repo: str, tag: str, name: str) -> str:
    return releases_url(repo, f"/download/{tag}/{name}")


def stable_tag_from_location(location: str) -> str:
    """The tag in the `Location` header of `/releases/latest`, or ""."""
    match = _TAG_PAGE.search((location or "").split("?")[0].rstrip("/"))
    return unquote(match.group("tag")) if match else ""


def html_to_text(fragment: str) -> str:
    """A release body's HTML (the Atom `content`) as plain lines, list items
    as "- " lines, which is the shape `release_notes.readable_body` reads."""
    text = re.sub(r"(?is)<(script|style).*?</\1>", "", fragment or "")
    text = re.sub(r"(?i)<li[^>]*>", "\n- ", text)
    text = re.sub(r"(?i)<(br|/p|/h[1-6]|/ul|/ol|/div)[^>]*>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", "", text)
    lines = (re.sub(r"[ \t]+", " ", line).strip() for line in html.unescape(text).splitlines())
    return "\n".join(line for line in lines if line)


def parse_atom(xml_text: str, repo: str) -> list:
    """The releases of a `releases.atom` feed as the dicts the updater already
    works with (`tag_name`, `name`, `body`), newest first, without `assets`
    (the feed does not list them: see `with_assets`). Raises ValueError for
    anything that is not a plain feed."""
    if not xml_text or "<!DOCTYPE" in xml_text or "<!ENTITY" in xml_text:
        raise ValueError("not an Atom feed")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"unreadable Atom feed: {exc}") from exc
    releases = []
    for entry in root.iter(f"{ATOM_NS}entry"):
        tag = ""
        for link in entry.findall(f"{ATOM_NS}link"):
            match = _TAG_PAGE.search((link.get("href") or "").rstrip("/"))
            if match and f"/{repo}/" in link.get("href", ""):
                tag = unquote(match.group("tag"))
                break
        if not tag:
            continue
        title = entry.findtext(f"{ATOM_NS}title") or ""
        content = entry.findtext(f"{ATOM_NS}content") or ""
        releases.append({"tag_name": tag, "name": title, "draft": False,
                         "body": html_to_text(content), "assets": []})
    if not releases:
        raise ValueError("the Atom feed lists no release")
    return releases


def with_assets(release: dict, repo: str, existing: set) -> dict:
    """*release* with an `assets` list of the files named in *existing*, each
    at its download URL (`browser_download_url`, as the API gives it)."""
    tag = release.get("tag_name", "")
    return dict(release, assets=[
        {"name": name, "browser_download_url": asset_url(repo, tag, name)}
        for name in ASSET_NAMES if name in existing])
