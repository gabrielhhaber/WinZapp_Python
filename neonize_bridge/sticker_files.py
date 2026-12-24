"""The file behind a sticker about to be sent (stickers.py, `send`).

Sending a sticker uploads nothing: the message points to a file already on
WhatsApp's servers. That file goes away after some weeks (media_links.py) while
the send itself is still accepted: everyone would get a sticker that does not
open and this account would be told it was sent. So the file, always small, is
downloaded first, as WhatsApp Web does (stickersRuntime.ts, `downloadMedia`):

- the link works: the sticker goes as it is;
- it expired and the sticker comes from a message: the account's phone is asked
  for the file (media_retry.py), which is uploaded again;
- the file cannot be had (a favourite with an old link has no message to ask
  about, or the phone no longer holds it): `Unsendable`, and nothing is sent.

A sound that expired refuses the whole sticker, for the reason forwarding.py
gives: a mute sticker nobody was told about is worse than a refusal.
"""
import logging

import media_links
import msgmap

log = logging.getLogger("bridge")


class Unsendable(Exception):
    """WhatsApp no longer has the sticker's file, nor does the phone."""


def animated_webp(data) -> bool:
    """Is this WebP file animated (the animation bit of its VP8X header)?"""
    head = bytes(data[:21])
    return (len(head) == 21 and head[:4] == b"RIFF" and head[8:16] == b"WEBPVP8X"
            and bool(head[20] & 0x02))


async def ready_to_send(s, sticker, serialized, in_thread):
    """`sticker` (a StickerMessage, changed in place) with a file that can be
    downloaded. `serialized` is the id of the message it comes from, or "".
    Raises Unsendable, or whatever else made the download fail."""
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message
    message = Message(stickerMessage=sticker)
    message.stickerMessage.ClearField("contextInfo")
    try:
        sound = msgmap.sound_of_sticker(message)
        if sound is not None:
            await media_links.fetch(s, sound, "", in_thread)
        data, from_phone = await media_links.fetch(s, message, serialized, in_thread)
    except Exception as error:
        if media_links.is_gone(error):
            raise Unsendable("404 not found: the sticker's file is gone") from error
        raise
    if from_phone:
        await in_thread(media_links.upload_again, s.client, "stickerMessage", sticker, data)
        log.info("sticker: its link was gone; uploaded again")
    # a favourite keeps only the file's fields: the file itself says it moves
    if not sticker.isAnimated and animated_webp(data):
        sticker.isAnimated = True
    return sticker
