"""Sticker routes of the bridge: favourite and recent stickers, and sending a
sticker that is already on WhatsApp's servers (a favourite, a recent one, one
from the sticker store or one received in a chat), sound included. The same
routes WinZapp's WPPConnect answers (client/api_patches/.../stickersController.ts).

A sticker travels as a *descriptor* (client/core/stickers.py): WhatsApp Web's
StickerModel fields, keys in base64. Sending one builds the StickerMessage from
it, uploading nothing, and wraps it as WhatsApp Web does
(WAWebE2EProtoGenerator): a sticker with a sound inside `audioStickerMessage`,
a Lottie sticker inside `lottieStickerMessage`.

Favourites are the app state's `favoriteSticker` entries (collection
regular_low, version 7, index [favoriteSticker, filehash]), read from the
bridge's mirror (app_state_mirror.py) and written as WhatsApp Web writes them:
a set with isFavorite true or false. WhatsApp Web's StickerAction carries the
sticker's sound in `audio` (StickerAudio), which numbers its fields as
AudioMessage does, so one is copied into the other through its bytes.

Recent stickers are the ones this account sent, from any of its devices,
kept by the store (store.py, recent_stickers).

A favourite's entry has only the file's fields. What it shows (emojis, label,
animated) comes from the store, which remembers it for every sticker seen in a
chat or favourited here (`sticker_words`): without it the list reads "sticker 1,
sticker 2", and a favourite sent from it would lose those words for everyone.
The file itself is checked before a send (sticker_files.py).

The pure functions are at the top (tested in test_stickers.py);
`register_routes` wires the routes to the server.
"""
import base64
import binascii
import logging
import re
import time

from aiohttp import web

import muse
import responses
import sticker_files

log = logging.getLogger("bridge")

FAVORITE_INDEX = "favoriteSticker"
FAVORITE_COLLECTION = "regular_low"
FAVORITE_VERSION = 7
LOTTIE_MIMETYPE = "application/was"
RECENT_LIMIT = 30
_HASH = re.compile(r"^[A-Za-z0-9+/_=-]{16,128}$")
_PATH = re.compile(r"^/[\x21-\x7e]{1,2048}$")
_URL = re.compile(r"^https://[\x21-\x7e]{1,2048}$")
#: whatsmeow's errors of a send that did not reach anybody; after any other the
#: message may have gone out (a timeout waiting for the answer, above all)
_NOT_SENT = ("server returned error", "websocket not connected")


def _b64(datum) -> str:
    return base64.b64encode(bytes(datum)).decode() if datum else ""


def _bytes(text) -> bytes:
    if not isinstance(text, str) or not _HASH.match(text):
        raise ValueError("invalid key or hash")
    try:
        return base64.b64decode(text.replace("-", "+").replace("_", "/"), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("invalid base64") from None


def send_failure_code(error) -> str:
    """The code of a send that raised `error`: refused, or nobody knows."""
    if muse.is_missing_secret(error):       # refused before anything left
        return "sticker_send_failed"
    text = str(error).lower()
    return ("sticker_send_failed" if any(mark in text for mark in _NOT_SENT)
            else "sticker_unconfirmed")


def _number(value) -> int:
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def sound_of(audio) -> dict:
    """An AudioMessage-shaped proto (a sticker's sound) as `stickerAudio`, or {}."""
    if audio is None or not (audio.directPath or audio.URL) or not audio.mediaKey:
        return {}
    return {"directPath": audio.directPath, "deprecatedMms3Url": audio.URL,
            "mediaKey": _b64(audio.mediaKey), "mediaKeyTimestamp": int(audio.mediaKeyTimestamp or 0),
            "filehash": _b64(audio.fileSHA256), "encFilehash": _b64(audio.fileEncSHA256),
            "size": int(audio.fileLength or 0),
            "mimetype": audio.mimetype or "audio/ogg; codecs=opus",
            "duration": int(audio.seconds or 0)}


def descriptor_of(sticker) -> dict:
    """A StickerMessage as a descriptor, or {} when it has no keys to point to."""
    if not sticker.fileSHA256 or not sticker.mediaKey or not (sticker.directPath or sticker.URL):
        return {}
    out = {"id": _b64(sticker.fileSHA256), "filehash": _b64(sticker.fileSHA256),
           "encFilehash": _b64(sticker.fileEncSHA256), "directPath": sticker.directPath,
           "deprecatedMms3Url": sticker.URL, "mediaKey": _b64(sticker.mediaKey),
           "mediaKeyTimestamp": int(sticker.mediaKeyTimestamp or 0),
           "mimetype": sticker.mimetype or "image/webp",
           "width": int(sticker.width or 0), "height": int(sticker.height or 0),
           "size": int(sticker.fileLength or 0)}
    for name in ("isAnimated", "isLottie", "isAvatar", "isAiSticker"):
        if getattr(sticker, name, False):
            out[name] = True
    emojis = [e for e in (sticker.emojis or "").split(" ") if e]
    if emojis:
        out["emojis"] = emojis
    if sticker.accessibilityLabel:
        out["accessibilityLabel"] = sticker.accessibilityLabel
    if sticker.premium:
        out["premium"] = int(sticker.premium)
    if sticker.HasField("audioMessage"):
        sound = sound_of(sticker.audioMessage)
        if sound:
            out["stickerAudio"] = sound
    return out


def _audio_message(sound):
    """A descriptor's `stickerAudio` as the AudioMessage inside the sticker."""
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import AudioMessage
    path, url = str(sound.get("directPath") or ""), str(sound.get("deprecatedMms3Url") or "")
    if not (_PATH.match(path) or _URL.match(url)):
        raise ValueError("sound without a path")
    audio = AudioMessage(mediaKey=_bytes(sound.get("mediaKey")),
                         mimetype=str(sound.get("mimetype") or "audio/ogg; codecs=opus"))
    if _PATH.match(path):
        audio.directPath = path
    if _URL.match(url):
        audio.URL = url
    for field, name in (("fileSHA256", "filehash"), ("fileEncSHA256", "encFilehash")):
        if sound.get(name):
            setattr(audio, field, _bytes(sound[name]))
    if _number(sound.get("size")):
        audio.fileLength = _number(sound["size"])
    if _number(sound.get("duration")):
        audio.seconds = _number(sound["duration"])
    if _number(sound.get("mediaKeyTimestamp")):
        audio.mediaKeyTimestamp = _number(sound["mediaKeyTimestamp"])
    return audio


def sticker_message(descriptor):
    """A descriptor -> the StickerMessage that points to the file already on
    WhatsApp's servers. ValueError when it lacks what that needs."""
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import StickerMessage
    if not isinstance(descriptor, dict):
        raise ValueError("sticker must be an object")
    path, url = str(descriptor.get("directPath") or ""), str(descriptor.get("deprecatedMms3Url") or "")
    if not (_PATH.match(path) or _URL.match(url)):
        raise ValueError("sticker without a path")
    lottie = bool(descriptor.get("isLottie")) or descriptor.get("mimetype") == LOTTIE_MIMETYPE
    sticker = StickerMessage(
        fileSHA256=_bytes(descriptor.get("filehash") or descriptor.get("id")),
        mediaKey=_bytes(descriptor.get("mediaKey")),
        mimetype=LOTTIE_MIMETYPE if lottie else "image/webp",
        width=_number(descriptor.get("width")) or 512,
        height=_number(descriptor.get("height")) or 512)
    if _PATH.match(path):
        sticker.directPath = path
    if _URL.match(url):
        sticker.URL = url
    if descriptor.get("encFilehash"):
        sticker.fileEncSHA256 = _bytes(descriptor["encFilehash"])
    if _number(descriptor.get("size")):
        sticker.fileLength = _number(descriptor["size"])
    if _number(descriptor.get("mediaKeyTimestamp")):
        sticker.mediaKeyTimestamp = _number(descriptor["mediaKeyTimestamp"])
    for name in ("isAnimated", "isAvatar", "isAiSticker"):
        if descriptor.get(name) is True:
            setattr(sticker, name, True)
    if lottie:
        sticker.isLottie = True
        sticker.isAnimated = True
    emojis = [e for e in descriptor.get("emojis") or [] if isinstance(e, str) and e.strip()]
    if emojis:
        sticker.emojis = " ".join(emojis[:12])
    if isinstance(descriptor.get("accessibilityLabel"), str) and descriptor["accessibilityLabel"].strip():
        sticker.accessibilityLabel = descriptor["accessibilityLabel"].strip()[:500]
    sticker.stickerSentTS = int(time.time() * 1000)
    sound = descriptor.get("stickerAudio")
    if isinstance(sound, dict) and sound:
        sticker.audioMessage.CopyFrom(_audio_message(sound))
    return sticker


def wrapped(sticker, context=None):
    """The Message that carries `sticker`, wrapped as WhatsApp Web wraps it."""
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import FutureProofMessage, Message
    if context is not None:
        sticker.contextInfo.CopyFrom(context)
    inner = Message(stickerMessage=sticker)
    if sticker.HasField("audioMessage"):
        return Message(audioStickerMessage=FutureProofMessage(message=inner))
    if sticker.isLottie:
        return Message(lottieStickerMessage=FutureProofMessage(message=inner))
    return inner


# ── favourites (app state) ───────────────────────────────────────────────────

def favorite_from_entry(index, value_bytes) -> dict:
    """A mirrored favoriteSticker entry -> its descriptor, or {} when it is not
    (or no longer) a favourite."""
    from neonize.proto.waSyncAction.WAWebProtobufSyncAction_pb2 import SyncActionValue
    if not isinstance(index, list) or len(index) < 2 or not index[1]:
        return {}
    try:
        value = SyncActionValue.FromString(bytes(value_bytes))
    except Exception:
        return {}
    if not value.HasField("stickerAction") or not value.stickerAction.isFavorite:
        return {}
    action = value.stickerAction
    if not action.mediaKey or not (action.directPath or action.URL):
        return {}
    out = {"id": index[1], "filehash": index[1], "encFilehash": _b64(action.fileEncSHA256),
           "directPath": action.directPath, "deprecatedMms3Url": action.URL,
           "mediaKey": _b64(action.mediaKey), "mimetype": action.mimetype or "image/webp",
           "width": int(action.width or 0), "height": int(action.height or 0),
           "size": int(action.fileLength or 0),
           "mediaKeyTimestamp": int((value.timestamp or 0) // 1000)}
    if action.isLottie:
        out.update(isLottie=True, isAnimated=True)
    if action.isAvatarSticker:
        out["isAvatar"] = True
    sound = sound_of(action.audio) if action.HasField("audio") else {}
    if sound:
        out["stickerAudio"] = sound
    return out


def favorite_value(descriptor, favorite, now_ms, device=0):
    """The SyncActionValue WhatsApp Web writes to (un)favourite a sticker
    (WAWebStickersFavoriteSyncAction.generateFavoriteSyncMutation)."""
    from neonize.proto.waSyncAction.WAWebProtobufSyncAction_pb2 import (
        StickerAction, SyncActionValue)
    sticker = sticker_message(descriptor)
    action = StickerAction(fileEncSHA256=sticker.fileEncSHA256, mediaKey=sticker.mediaKey,
                           mimetype=sticker.mimetype, height=sticker.height,
                           width=sticker.width, isFavorite=bool(favorite))
    if sticker.directPath:
        action.directPath = sticker.directPath
    if sticker.URL:
        action.URL = sticker.URL
    if sticker.fileLength:
        action.fileLength = sticker.fileLength
    if sticker.isLottie:
        action.isLottie = True
    if device:
        action.deviceIDHint = int(device)
    if favorite and sticker.HasField("audioMessage"):
        action.audio.MergeFromString(sticker.audioMessage.SerializeToString())
    value = SyncActionValue(timestamp=int(now_ms))
    value.stickerAction.CopyFrom(action)
    return value


def favorite_mutation(descriptor, favorite, now_ms, device=0):
    """(index, version, SyncActionValue, remove) for app_state_mirror.send."""
    sticker = sticker_message(descriptor)
    return ([FAVORITE_INDEX, _b64(sticker.fileSHA256)], FAVORITE_VERSION,
            favorite_value(descriptor, favorite, now_ms, device), False)


def with_words(descriptor, words) -> dict:
    """`descriptor` plus the `words` ({filehash: what the sticker shows}) it does
    not say itself."""
    return {**words.get(descriptor.get("filehash") or descriptor.get("id"), {}), **descriptor}


def known_words(db, filehashes) -> dict:
    """What the store knows the stickers `filehashes` show: the words it
    remembers, else those of the recent stickers (kept before it did)."""
    from store import sticker_words_of
    wanted = set(filehashes)
    found = db.sticker_words(wanted)
    if wanted - set(found):
        for recent in recents_of(db.recent_stickers(RECENT_LIMIT)):
            words = sticker_words_of(recent)
            if words and recent["filehash"] in wanted:
                found.setdefault(recent["filehash"], words)
    return found


def favorites_of(entries) -> list:
    """The mirror's favoriteSticker entries -> descriptors, newest first."""
    rows = []
    for index, _version, value in entries:
        descriptor = favorite_from_entry(index, value)
        if descriptor:
            rows.append(descriptor)
    return sorted(rows, key=lambda d: -d.get("mediaKeyTimestamp", 0))


def recents_of(rows) -> list:
    """The store's recent stickers [(filehash, raw media record)] -> descriptors."""
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message
    import msgmap
    out = []
    for _filehash, raw in rows:
        try:
            inner = msgmap.unwrap(Message.FromString(bytes(raw)))
        except Exception:
            continue
        if inner.HasField("stickerMessage"):
            descriptor = descriptor_of(inner.stickerMessage)
            if descriptor:
                out.append(descriptor)
    return out


def stored_sticker(raw):
    """The StickerMessage of a stored message's media record, or None."""
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message
    import msgmap
    if not raw:
        return None
    try:
        inner = msgmap.unwrap(Message.FromString(bytes(raw)))
    except Exception:
        return None
    return inner.stickerMessage if inner.HasField("stickerMessage") else None


def message_id_of(serialized) -> str:
    """'false_<chat>_<ID>[_<participant>]' -> '<ID>'; ValueError otherwise."""
    parts = str(serialized or "").split("_")
    if len(parts) < 3 or parts[0] not in ("true", "false") or not parts[2]:
        raise ValueError("invalid message id")
    return parts[2]


def register_routes(r, *, session, ok, destination_of, store_sent, announce_copy,
                    quoted_context):
    """Wire the sticker routes to the aiohttp router `r`."""
    import asyncio
    import app_state_mirror

    async def in_thread(func, *args):
        return await asyncio.get_running_loop().run_in_executor(None, func, *args)

    def error(message, status=500, code=None):
        body = {"status": "error", "message": str(message)}
        if code:
            body["code"] = code
        return web.json_response(body, status=status)

    def connected(s):
        return s.client is not None and s.status == "CONNECTED"

    def device_of(s):
        try:
            return int(getattr(s.client.get_me().JID, "Device", 0) or 0)
        except Exception:
            return 0

    def favorites(s):
        if not app_state_mirror.supported():
            raise RuntimeError("this neonize build does not mirror the app state")
        # by name: an account linked before the bridge kept this index has the
        # collection marked complete, without its older favourites
        if not app_state_mirror.ensure_seeded(s, FAVORITE_COLLECTION, name=FAVORITE_INDEX):
            raise RuntimeError("favourite stickers not synced yet")
        return favorites_of(app_state_mirror.mirror_of(s).entries(FAVORITE_INDEX))

    def named_favorites(s):
        listed = favorites(s)
        words = known_words(s.db, [d["filehash"] for d in listed])
        return [with_words(d, words) for d in listed]

    def message_sticker(s, serialized):
        sticker = stored_sticker(s.db.media_record(message_id_of(serialized)))
        if sticker is None:
            raise LookupError("sticker message not found")
        return sticker

    async def list_favorites(req):
        s = session(req)
        if not connected(s):
            return responses.disconnected()
        try:
            return ok(status="success", response=await in_thread(named_favorites, s))
        except Exception as e:
            log.exception("stickers/favorites")
            return error(e, 503, "stickers_unavailable")

    async def list_recent(req):
        s = session(req)
        rows = await in_thread(s.db.recent_stickers, RECENT_LIMIT)
        return ok(status="success", response=recents_of(rows))

    async def send(req):
        s = session(req)
        try:
            body = await req.json()
            destination, descriptor = destination_of(body["phone"]), None
            if body.get("messageId"):
                sticker = await in_thread(message_sticker, s, body["messageId"])
                if sticker.HasField("contextInfo"):
                    sticker.ClearField("contextInfo")
            else:
                descriptor = body.get("sticker")
                sticker = sticker_message(descriptor)
        except LookupError as e:
            return error(e, 404, "sticker_message_not_found")
        except (KeyError, ValueError, TypeError) as e:
            return error("invalid request: %s" % e, 400, "invalid_sticker")
        if getattr(destination, "Server", "") == "newsletter":
            # a channel takes unencrypted media, uploaded again: not this route
            return error("stickers are not sent to channels from here", 422, "sticker_not_sendable")
        if not connected(s):
            return responses.disconnected()
        context = None
        if body.get("quotedMessageId"):
            context = quoted_context(s, str(body["quotedMessageId"]),
                                     fallback=body.get("quotedMessage"))
            if context is None:
                log.info("quoted message not stored: sticker not sent")
                return responses.missing_quote()
        try:
            if descriptor is not None:
                words = await in_thread(known_words, s.db, [_b64(sticker.fileSHA256)])
                sticker = sticker_message(with_words(descriptor, words))
            await sticker_files.ready_to_send(
                s, sticker, str(body.get("messageId") or ""), in_thread)
        except sticker_files.Unsendable as e:
            log.info("sticker not sent: its file is gone")
            return error(e, 422, "sticker_not_sendable")
        except Exception as e:
            log.exception("stickers/send: file")
            return error(e, 503, "sticker_send_failed")
        message = wrapped(sticker, context)
        try:
            resp = await in_thread(s.client.send_message, destination, message)
        except Exception as e:
            log.exception("stickers/send")
            return error(e, 503, send_failure_code(e))
        answer = store_sent(s, destination, resp)
        announce_copy(s, resp.ID)
        return answer

    async def favorite(req):
        s = session(req)
        try:
            body = await req.json()
            want = body["favorite"]
            if not isinstance(want, bool):
                raise ValueError("favorite must be true or false")
            if body.get("messageId"):
                sticker = await in_thread(message_sticker, s, body["messageId"])
                descriptor = descriptor_of(sticker)
                if not descriptor:
                    raise ValueError("the sticker has no keys")
            else:
                descriptor = body.get("sticker")
                sticker_message(descriptor)          # validates it
        except LookupError as e:
            return error(e, 404, "sticker_message_not_found")
        except (KeyError, ValueError, TypeError) as e:
            return error("invalid request: %s" % e, 400, "invalid_sticker")
        if not connected(s):
            return responses.disconnected()
        mutation = favorite_mutation(descriptor, want, int(time.time() * 1000), device_of(s))
        try:
            await in_thread(app_state_mirror.send, s, FAVORITE_COLLECTION, [mutation])
        except Exception as e:
            log.exception("stickers/favorite")
            return error(e, 503, "stickers_unavailable")
        if want:
            try:
                await in_thread(s.db.keep_sticker_words, mutation[0][1], time.time(), descriptor)
            except Exception:           # WhatsApp has the favourite already
                log.exception("stickers/favorite: words not kept")
        return ok(status="success", response={"favorite": want})

    async def favorite_state(req):
        s = session(req)
        try:
            body = await req.json()
            sticker = await in_thread(message_sticker, s, body["messageId"])
        except LookupError as e:
            return error(e, 404, "sticker_message_not_found")
        except (KeyError, ValueError, TypeError) as e:
            return error("invalid request: %s" % e, 400, "invalid_message_id")
        if not connected(s):
            return responses.disconnected()
        try:
            listed = await in_thread(favorites, s)
        except Exception as e:
            log.exception("stickers/favorite-state")
            return error(e, 503, "stickers_unavailable")
        filehash = _b64(sticker.fileSHA256)
        return ok(status="success",
                  response={"favorite": any(d["filehash"] == filehash for d in listed)})

    async def remove_recent(req):
        s = session(req)
        try:
            filehash = str((await req.json())["id"])
            if not _HASH.match(filehash):
                raise ValueError("invalid id")
        except (KeyError, ValueError, TypeError) as e:
            return error("invalid request: %s" % e, 400, "invalid_sticker")
        removed = await in_thread(s.db.remove_recent_sticker, filehash)
        return ok(status="success", response={"removed": bool(removed)})

    p = "/api/{tok}/stickers/"
    r.add_get(p + "favorites", list_favorites)
    r.add_get(p + "recent", list_recent)
    r.add_post(p + "send", send)
    r.add_post(p + "favorite", favorite)
    r.add_post(p + "favorite-state", favorite_state)
    r.add_post(p + "recent/remove", remove_recent)
