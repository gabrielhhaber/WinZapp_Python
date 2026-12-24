"""Sending again a file that is already on WhatsApp's servers: a forward
(server.py, `_forward`) or a sticker (sticker_files.py).

Such a message uploads nothing, it points to the old file. WhatsApp accepts it
whether or not the file is still there, so a dead link used to go out as a photo
or a voice message that opens for nobody, and was announced as forwarded.
Measured on a live account (2026-12-23): every sampled link past its date (`oe`
in the path) answered 403, and more than half of the videos, documents and
received stickers *within* it answered 404 or 410. The date decides nothing;
the server is asked.

- the server has the file: the message goes as it is, nothing is downloaded;
- it does not: the copy the client kept, when it has one, is uploaded again
  under a new key (`CopyWanted` asks for it; client/core/forward_copy.py);
- there is no such copy: the account's phone is asked for the file
  (media_retry.py), which is uploaded the same way. The copy comes first
  because it needs neither the phone online nor the wait;
- nobody can give it: the error is raised and nothing is sent.

The stored original keeps its own key and link: the phone encrypts its answer to
a later request with that key. The new upload is remembered in memory for a
while instead, for the other targets of the same forward.
"""
import base64
import hashlib
import logging
import time
from collections import OrderedDict

import media_retry
import msgmap
import transfers

log = logging.getLogger("bridge")

PROBE_TIMEOUT = 8
ORIGIN = "https://web.whatsapp.com"
DEFAULT_HOST = "mmg.whatsapp.net"
#: message field -> the CDN's name of the kind (whatsmeow's mediaTypeToMMSType)
MMS = {"imageMessage": "image", "stickerMessage": "image", "videoMessage": "video",
       "audioMessage": "audio", "documentMessage": "document"}
#: what is computed from the encrypted file or its key: wrong after an upload
#: under another key (a video would stop while playing, a thumbnail not open)
KEYED_FIELDS = (
    "streamingSidecar", "firstScanSidecar", "firstScanLength", "scansSidecar",
    "scanLengths", "midQualityFileSHA256", "midQualityFileEncSHA256",
    "thumbnailDirectPath", "thumbnailSHA256", "thumbnailEncSHA256",
    "firstFrameSidecar", "firstFrameLength", "processedVideos",
    "staticURL", "metadataURL", "dashManifestURL")

#: re-uploads remembered per session, and for how long
KEPT, KEPT_SECONDS = 32, 3600


class CopyWanted(Exception):
    """The file is gone and the client said it kept a copy: it is asked for it."""

    status, code = 409, "media_copy_wanted"


def is_gone(error) -> bool:
    """Is it the file that is missing, not the network or a silent phone?"""
    return (not isinstance(error, media_retry.PhoneDidNotAnswer)
            and transfers.status_for_download_error(error) == 410)


def refusal(error):
    """(HTTP status, code) of a send given up because of its file. The code is
    "" when the phone could not even be asked: nothing is known about its copy."""
    code = media_retry.failure_code(error) or media_retry.failure_code(error.__cause__)
    if isinstance(error, media_retry.PhoneDidNotAnswer):
        return 504, code
    return transfers.status_for_download_error(error), code


def probe_url(host, path, enc_hash, mms) -> str:
    """The address whatsmeow downloads `path` from (download.go)."""
    return (f"https://{host}{path}&hash={base64.urlsafe_b64encode(enc_hash).decode()}"
            f"&mms-type={mms}&__wa-mms=")


def served(client, field, media, get=None) -> bool:
    """Does WhatsApp's server still have this file? Reads only the answer's
    headers. False also when it could not be asked: the download that follows
    then has the last word. Runs on a thread."""
    if get is None:
        import requests
        get = requests.get
    if not media.directPath.startswith("/"):
        return False
    try:
        hosts = client.media_conn().get("hosts") if hasattr(client, "media_conn") else None
        url = probe_url((hosts or [DEFAULT_HOST])[0], media.directPath,
                        media.fileEncSHA256, MMS[field])
        with get(url, stream=True, timeout=PROBE_TIMEOUT,
                 headers={"Origin": ORIGIN, "Referer": ORIGIN + "/"}) as response:
            return response.status_code == 200
    except Exception as error:
        log.info("media link: not checked (%s)", type(error).__name__)
        return False


def upload_again(client, field, media, data) -> None:
    """Uploads `data` and points `media` (changed in place) at it."""
    from neonize.utils.enum import MediaType

    import forwarding
    kind = {"image": MediaType.MediaImage, "video": MediaType.MediaVideo,
            "audio": MediaType.MediaAudio, "document": MediaType.MediaDocument}[MMS[field]]
    forwarding.uploaded(media, client.upload(data, kind))
    for name in KEYED_FIELDS:
        if name in media.DESCRIPTOR.fields_by_name:
            media.ClearField(name)


async def fetch(s, message, serialized, in_thread):
    """(bytes of `message`'s file, True when it had to come from the phone).
    `serialized`: the id of the stored message it belongs to, or "" (the phone
    is then never asked). Raises what made it impossible."""
    async def download(m):
        return await in_thread(s.client.download_any, m)
    try:
        return await download(message), False
    except Exception as error:
        if not serialized or not is_gone(error):
            raise
        return await media_retry.recover_async(
            s, message, serialized, download, error), True


def _remembered(s):
    kept = getattr(s, "media_uploaded_again", None)
    if kept is None:
        kept = s.media_uploaded_again = OrderedDict()
    return kept


def same_file(media, copy) -> bytes:
    """The bytes of `copy` (base64) when they are the file of `media`, else b""."""
    from chat_sending import base64_data
    try:
        data, _ = base64_data(copy)
    except ValueError:
        return b""
    return data if hashlib.sha256(data).digest() == media.fileSHA256 else b""


async def ready_to_forward(s, message, serialized, in_thread, offered=False, copy=""):
    """`message` (changed in place), the forward of the stored message
    `serialized`, pointing to a file that can be downloaded. `offered`: the
    client has a copy of the file; `copy`: that copy, in base64."""
    field = msgmap.media_field(message)
    media = getattr(message, field) if field in MMS else None
    if media is None or not media.mediaKey or "@newsletter" in serialized:
        return message      # no file, or a channel's: plain, or uploaded just now
    kept, now = _remembered(s), time.monotonic()
    again = kept.get(serialized)
    if again is not None and now - again[0] < KEPT_SECONDS:
        _take_file(media, again[1])
        return message
    if field == "stickerMessage":
        import sticker_files
        old_path = media.directPath
        await sticker_files.ready_to_send(s, media, serialized, in_thread)
        if media.directPath != old_path:
            _remember(kept, serialized, now, media)
        return message
    if await in_thread(served, s.client, field, media):
        return message
    data = await in_thread(same_file, media, copy) if copy else b""
    source = "client's copy"
    if not data:
        if copy:
            log.info("media link: the client's copy is not the message's file")
        elif offered:
            raise CopyWanted("the file is gone: send the copy")
        source = "phone"
        data, from_phone = await fetch(s, message, serialized, in_thread)
        if not from_phone:
            return message
    await in_thread(upload_again, s.client, field, media, data)
    log.info("media link: %s was gone; uploaded again from the %s", MMS[field], source)
    _remember(kept, serialized, now, media)
    return message


def _remember(kept, serialized, now, media) -> None:
    """Keeps the new upload of a stored message's file for its other targets."""
    renewed = type(media)()
    renewed.CopyFrom(media)
    kept[serialized] = (now, renewed)
    kept.move_to_end(serialized)
    while len(kept) > KEPT:
        kept.popitem(last=False)


def _take_file(media, source) -> None:
    """Points `media` at the file of `source`, keeping its own caption, marks..."""
    for name in ("URL", "directPath", "mediaKey", "fileEncSHA256", "fileSHA256",
                 "fileLength", "mediaKeyTimestamp"):
        setattr(media, name, getattr(source, name))
    if getattr(source, "isAnimated", False):    # read from the sticker's file
        media.isAnimated = True
    for name in KEYED_FIELDS:
        if name in media.DESCRIPTOR.fields_by_name:
            media.ClearField(name)
