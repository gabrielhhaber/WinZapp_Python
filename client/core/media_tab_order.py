"""Order and size of the messages listed in the Media tab of the chat data window.

Pure and message-shaped (no wx), like core/group_media_history.py, so the ordering can
be tested without a window. The tab loads a chat's media oldest first; this module only
re-orders that list for display, it never changes what is in it.
"""

from core.incremental_sync import message_timestamp
from core.utils import normalize_for_search

# The order the "Sort by" control offers, first = what the tab has always shown.
MEDIA_SORT_ORDERS = ("oldest", "newest", "largest", "smallest", "name")
DEFAULT_MEDIA_SORT = MEDIA_SORT_ORDERS[0]

# Where the size of a photo, video or audio is kept. Deliberately not ``fileLength``:
# that field already gates the automatic download size limit and the AI-description size
# limits (main_window/media.py, core/ai_media/auto.py, status_tab/status_ai.py), and
# those have never seen a size for these types. Only a document's size lives in
# ``fileLength`` (it is what its message line shows).
MEDIA_SIZE_KEY = "fileSize"

_BODY_TYPES = (
    "imageMessage", "videoMessage", "audioMessage", "documentMessage",
    "stickerMessage", "ptvMessage",
)
_TEXT_BODY_TYPES = ("conversation", "extendedTextMessage", "text")


def _body(msg: dict):
    """The message-type payload of *msg*, whichever way the record nests it."""
    if not isinstance(msg, dict):
        return None
    msg_type = msg.get("messageType") or msg.get("type") or ""
    nested = msg.get("message")
    if isinstance(nested, dict) and nested.get(msg_type) is not None:
        return nested.get(msg_type)
    return msg.get(msg_type)


def wpp_media_size(wpp_msg: dict) -> int:
    """Bytes of the file a message from the engine carries, 0 when it reports none.

    Both engines put it in ``size``; a forwarded message may only have it inside
    ``mediaData``, like a document's. Kept on the stored message as ``fileLength`` so
    the Media tab can show it and sort by it (under MEDIA_SIZE_KEY, never ``fileLength``).
    """
    if not isinstance(wpp_msg, dict):
        return 0
    media_data = wpp_msg.get("mediaData") if isinstance(wpp_msg.get("mediaData"), dict) else {}
    for source in (wpp_msg, media_data):
        for key in ("size", "fileLength"):
            try:
                size = int(source.get(key))
            except (TypeError, ValueError):
                continue
            if size > 0:
                return size
    return 0


def media_file_size(msg: dict):
    """Size of the file *msg* carries in bytes, or None when it is not known.

    Only a media payload has one: a link (a text message) has none, and neither does a
    payload with no positive whole number in ``fileLength`` (a document) or MEDIA_SIZE_KEY
    (everything else).
    """
    body = _body(msg)
    if not isinstance(body, dict):
        return None
    for key in ("fileLength", MEDIA_SIZE_KEY):
        try:
            size = int(body.get(key))
        except (TypeError, ValueError):
            continue
        if size > 0:
            return size
    return None


def media_display_name(msg: dict) -> str:
    """What a person would call this item when scanning a list by name.

    A document's file name, else its title; a link's address; otherwise the caption.
    Empty when there is nothing to sort by.
    """
    body = _body(msg)
    if isinstance(body, dict):
        for key in ("fileName", "title", "caption", "matchedText", "canonicalUrl", "text"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""
    return body.strip() if isinstance(body, str) else ""


def sort_media_messages(messages, order: str) -> list:
    """*messages* in the requested order, as a new list; the sort is stable.

    ``oldest`` / ``newest`` follow the message time (equal times keep their incoming
    order). ``largest`` / ``smallest`` put the items with no known size last in both
    directions, so an unknown size never reads as "smallest". ``name`` is
    accent- and case-insensitive and puts nameless items last. An unknown *order* leaves
    the list as it came.
    """
    items = list(messages)
    if order == "oldest":
        return sorted(items, key=message_timestamp)
    if order == "newest":
        return sorted(items, key=message_timestamp, reverse=True)
    if order in ("largest", "smallest"):
        known = [m for m in items if media_file_size(m) is not None]
        unknown = [m for m in items if media_file_size(m) is None]
        known.sort(key=media_file_size, reverse=(order == "largest"))
        return known + unknown
    if order == "name":
        named = [(normalize_for_search(media_display_name(m), "nfd"), m) for m in items]
        with_name = sorted((p for p in named if p[0]), key=lambda p: p[0])
        without = [p for p in named if not p[0]]
        return [m for _, m in with_name] + [m for _, m in without]
    return items
