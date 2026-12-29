"""How a link preview is read out next to its message text.

Pure functions, no wx and no settings access: ``core.utils.link_preview_text``
reads the two options (``user_interface.link_preview_position`` and
``user_interface.link_preview_verbosity``) and passes them here.

Brief reads the page title and the domain; detailed adds the description.
Anything the listener would hear twice is dropped: a part already contained in
an earlier part or in the message text itself.
"""

from __future__ import annotations

from urllib.parse import urlparse

from core.link_preview import decode_html_entities, find_first_url

POSITION_BEFORE = "before"
POSITION_AFTER = "after"
POSITIONS = (POSITION_BEFORE, POSITION_AFTER)

VERBOSITY_BRIEF = "brief"
VERBOSITY_DETAILED = "detailed"
VERBOSITIES = (VERBOSITY_DETAILED, VERBOSITY_BRIEF)


#: The drop-down of Settings > Messages: every (position, verbosity), in order.
STYLES = tuple((p, v) for p in POSITIONS for v in VERBOSITIES)
STYLE_LABEL_KEYS = tuple(f"ui_link_preview_style_{p}_{v}" for p, v in STYLES)


def style_index(position, verbosity) -> int:
    """Index in STYLES of the stored options; unknown values mean the default."""
    return STYLES.index((normalize_position(position), normalize_verbosity(verbosity)))


def style_at(index: int) -> tuple[str, str]:
    """The (position, verbosity) a drop-down row stands for (-1: the default)."""
    return STYLES[index if 0 <= index < len(STYLES) else 0]


def normalize_position(value) -> str:
    return value if value in POSITIONS else POSITION_BEFORE


def normalize_verbosity(value) -> str:
    return value if value in VERBOSITIES else VERBOSITY_DETAILED


def reading_options(settings) -> tuple:
    """(shown, position, verbosity) as the three options currently read.

    What a row's preview depends on besides the message: a row written under
    other options is not the row these would write.
    """
    ui = settings.get("user_interface") if isinstance(settings, dict) else None
    ui = ui if isinstance(ui, dict) else {}
    return (bool(ui.get("show_link_previews", True)),
            normalize_position(ui.get("link_preview_position")),
            normalize_verbosity(ui.get("link_preview_verbosity")))


def preview_options_changed(old: tuple, settings) -> bool:
    """Whether the options *settings* holds now differ from *old*, the
    reading_options() taken before they were saved: the open conversation's
    rows are then written again."""
    return reading_options(settings) != tuple(old)


def link_domain(ext: dict, text: str) -> str:
    """The host of the previewed link, without a leading ``www.``, or ""."""
    for candidate in (
        find_first_url(text or ""),
        ext.get("canonicalUrl") or "",
        ext.get("matchedText") or "",
    ):
        if not candidate:
            continue
        try:
            host = urlparse(candidate).hostname or ""
        except ValueError:
            continue
        if host:
            return host[4:] if host.startswith("www.") else host
    return ""


def _already_said(part: str, said: list[str]) -> bool:
    low = part.casefold()
    if len(low) < 4:
        # A very short part ("A") is inside almost any text: only an exact repeat counts.
        return any(low == other.casefold().strip() for other in said if other)
    return any(low in other.casefold() for other in said if other)


def preview_parts(ext: dict, text: str, verbosity: str) -> list[str]:
    """The pieces of the preview to read, in order, without repeats."""
    title = decode_html_entities(ext.get("title") or "").strip()
    description = decode_html_entities(ext.get("description") or "").strip()
    if not (title or description):
        return []      # nothing WhatsApp resolved: the domain alone is no preview
    domain = link_domain(ext, text)
    parts: list[str] = []
    # The domain sits inside the URL the text keeps, so only the title and the
    # description are compared with the text; every part is compared with the
    # parts already read.
    candidates = [(title, True), (domain, False)]
    if normalize_verbosity(verbosity) == VERBOSITY_DETAILED:
        candidates.append((description, True))
    for part, check_text in candidates:
        if not part:
            continue
        said = parts + ([text] if check_text and text else [])
        if _already_said(part, said):
            continue
        parts.append(part)
    return parts


_SENTENCE_END = (".", "!", "?", "\u2026", ":", ";", "\u061f", "\u061b", "\u3002", "\uff01", "\uff1f", "\u0964")


def _then(first: str, second: str) -> str:
    """*second* after *first* as the next sentence: a full stop between them
    unless *first* already ends one ("Great page!" then "Text", not "Great page!.
    Text"), and a message that ends in a line break stays on its own line."""
    stripped = first.rstrip(" ")
    if stripped.endswith("\n"):
        return f"{stripped}{second}"
    if stripped.endswith(_SENTENCE_END):
        return f"{stripped} {second}"
    return f"{stripped}. {second}"


def format_link_preview(ext: dict, text: str, position: str, verbosity: str) -> str:
    """The message *text* with its preview before or after it."""
    parts = preview_parts(ext, text, verbosity)
    if not parts:
        return text
    preview = parts[0]
    for part in parts[1:]:
        preview = _then(preview, part)
    if not text:
        return preview
    if normalize_position(position) == POSITION_AFTER:
        return _then(text, preview)
    return _then(preview, text)
