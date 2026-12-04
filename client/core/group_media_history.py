"""Read a chat's whole media history for the Media tab of the chat data window.

A busy group holds far more messages than any fixed cap. The tab used to ask
for the first 20000 messages in oldest-first order, so a group past that size
showed only its oldest media (a window of two months from years back) and
nothing recent. The history is now read page by page to the end, and only the
messages that belong to a Media category are kept, so memory stays bounded by
the media count rather than by the message count.
"""

from core.utils import group_media_category

PAGE_SIZE = 2000


def load_media_records(db, jid: str, page_size: int = PAGE_SIZE) -> list:
    """Every message of *jid* that the Media tab can list, oldest first.

    Raises whatever the database raises; the caller decides how to report it.
    """
    media = []
    offset = 0
    while True:
        page = db.get_messages_asc(jid, limit=page_size, offset=offset) or []
        media.extend(m for m in page if group_media_category(m))
        if len(page) < page_size:
            return media
        offset += page_size
