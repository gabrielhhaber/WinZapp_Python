"""This computer's copy of a media, offered to the engine for a forward.

A forward sends no file, it points to the one on WhatsApp's servers, which goes
away after some weeks. The Neonize bridge can then ask the phone, which has to
be online and still hold it. A media opened once in WinZapp is stored here too,
so the forward says so (`localCopy`), and only an engine whose server lost the file
answers that it wants the copy (neonize_bridge/media_links.py): the request is
then made again with the file in it. Nothing is read or sent before that.
WPPConnect ignores the field.

Stickers are left out: their files are checked and recovered on their own
(neonize_bridge/sticker_files.py).
"""

import base64
import logging
import os

from core.media_link import linked_size, read_link_file
from core.media_on_disk import stored_path
from core.media_save import is_usable_cache_file
from core.utils import decrypt_bytes

#: the bridge's answer when the file is gone and a copy was offered
WANTED = "media_copy_wanted"
#: a larger file is not offered: the request carries it whole, in base64
MAX_BYTES = 64 * 1024**2
_WRAPPERS = ("ephemeralMessage", "viewOnceMessage", "viewOnceMessageV2",
             "documentWithCaptionMessage", "editedMessage")
_KINDS = ("audioMessage", "imageMessage", "videoMessage", "documentMessage")


def _kind_of(message) -> str:
    while isinstance(message, dict):
        for kind in _KINDS:
            if message.get(kind):
                return kind
        message = next((message[w].get("message") for w in _WRAPPERS
                        if isinstance(message.get(w), dict)), None)
    return ""


def copy_path(msg) -> str:
    """Where this computer keeps the file of *msg*, "" when it does not."""
    kind = _kind_of((msg or {}).get("message"))
    if not kind:
        return ""
    try:
        path = stored_path(msg, kind)
    except RuntimeError:        # no active account
        return ""
    # Fernet's text is 4/3 of the file
    if (path and is_usable_cache_file(path)
            and os.path.getsize(path) <= MAX_BYTES * 4 // 3 + 1024
            and linked_size(read_link_file(path)) <= MAX_BYTES):
        return path
    return ""


def _read(path, key) -> str:
    """The file in base64, "" when it cannot be read or is too large."""
    try:
        with open(path, "rb") as stored:
            data = decrypt_bytes(stored.read(), key)
    except Exception as error:
        logging.warning("[forward_copy] stored copy not read (%s)", type(error).__name__)
        return ""
    return base64.b64encode(data).decode() if 0 < len(data) <= MAX_BYTES else ""


def post_forward(post, url, payload, msg, key, **options):
    """`post(url, json=payload, **options)`, offering the stored copy of *msg*
    and sending it when the engine wants it. The final response."""
    path = copy_path(msg)
    if not path:
        return post(url, json=payload, **options)
    response = post(url, json={**payload, "localCopy": True}, **options)
    if response.status_code != 409 or WANTED not in response.text:
        return response
    copy = _read(path, key)
    # without it the engine is left to ask the phone
    return post(url, json={**payload, "copy": copy} if copy else payload, **options)
