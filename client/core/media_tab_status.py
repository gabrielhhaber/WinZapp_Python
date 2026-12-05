"""What the Media tab of the chat data window says while it has no rows.

An empty list and a list still being fetched look the same to a screen reader
user: nothing is read. This picks the sentence for each case so the tab can say
which one it is. Pure, so it is tested without a window.
"""

import time

from core.utils import (
    GROUP_MEDIA_FILTER_DOWNLOADED, GROUP_MEDIA_FILTER_NOT_DOWNLOADED,
)

LOADING_KEY = "media_tab_loading"
EMPTY_KEY = "group_media_empty"
EMPTY_DOWNLOADED_KEY = "media_tab_empty_downloaded"
EMPTY_NOT_DOWNLOADED_KEY = "media_tab_empty_not_downloaded"

# The same sentence twice in this long is one announcement: ticking a category
# with Enter can raise both the activation and the checked event.
REPEAT_WINDOW = 0.5


def media_status_key(loaded: bool, count: int, media_filter: str, searching: bool = False):
    """The i18n key to show and speak, or None when the list has rows.

    *loaded* is whether the chat's media history has been read yet. A search
    that finds nothing uses the generic sentence: "nothing downloaded" would
    be wrong for it.
    """
    if not loaded:
        return LOADING_KEY
    if count:
        return None
    if searching:
        return EMPTY_KEY
    if media_filter == GROUP_MEDIA_FILTER_DOWNLOADED:
        return EMPTY_DOWNLOADED_KEY
    if media_filter == GROUP_MEDIA_FILTER_NOT_DOWNLOADED:
        return EMPTY_NOT_DOWNLOADED_KEY
    return EMPTY_KEY


def is_repeat(last, text: str, now: float = None) -> bool:
    """True when *last* (``(text, time)`` or None) already said *text* a moment ago."""
    if not last or last[0] != text:
        return False
    now = time.monotonic() if now is None else now
    return now - last[1] < REPEAT_WINDOW
