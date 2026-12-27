"""Re-upload of a media the CDN no longer serves (issue #747, item 3).

A media's link expires after a few weeks (the download fails with 403, 404 or
410) but the account's own phone still holds the file and can upload it again:
WhatsApp Web sends a *media retry receipt* and the phone answers with a
notification, encrypted with the media key, carrying the new `directPath`.
whatsmeow has both halves; WinZapp's neonize build exports them
(`send_media_retry`, `decrypt_media_retry`, `MediaRetryEv`; patch neonize 0021).

The request asks the phone to keep the media key (whatsmeow patch 0020): without
it the phone encrypts the new upload under a random key its answer does not
carry, and the file has the right size but fails the HMAC (issues #766, #1254;
`right_size_wrong_mac`). Seeing that again means the DLL is an older one, or the
phone's WhatsApp ignores the field.

`download_async` is what `GET /message/get-media` (server.py) calls: it tries the
download as before and, only when it failed with an expired-link answer,
asks the phone, waits for its answer (`TIMEOUT`), opens it and downloads again
from the new path. A phone that no longer has the file answers "not found", and
the error then carries a 404 so `transfers.status_for_download_error` answers
410 (the client remembers the media as expired). A request that never left (the
session stopped meanwhile) is `PhoneNotAsked`, a 500: the media may still be on
the phone. Any other failure is raised as it was. A build without the calls (an
older neonize) never retries.

Pure functions at the top (tested in test_media_retry.py). Nothing here logs a
JID, a name or a key.
"""
import asyncio
import base64
import logging
import os
import re
import tempfile
import threading
import time

import msgmap

log = logging.getLogger("bridge")

#: how long to wait for the phone's answer: a busy phone took longer than 25 s
#: and answered in 3 s minutes later (issue #766). Below the client's 60 s
#: read timeout (main_window/media.py), with room for the download after it:
#: a client that gave up would ask again and wake the phone a second time.
TIMEOUT = 40.0
#: the whole of a retry that asks twice (both asks and the first download) stays
#: under the same 60 s: the second ask gets what is left of it, or is not made
BUDGET = 55.0
#: a second ask with less than this left could not be answered in time
MIN_SECOND_ASK = 5.0
_clock = time.monotonic
#: the answers of a link that expired (the others are real faults)
EXPIRED_MARKS = re.compile(r"\b(?:403|404|410)\b|not found|forbidden")
#: a network fault quotes the address, whose path may hold any of those numbers
_ADDRESS = re.compile(r"https?://\S+")
#: neonize's error of a session that is not running: nothing about the media
_NO_CLIENT = "client not found"
MEDIA_FIELDS = ("imageMessage", "videoMessage", "audioMessage", "documentMessage",
                "stickerMessage", "ptvMessage")


class MediaGone(Exception):
    """The phone no longer has the media; the text makes the route answer 410."""

    code = "media_gone_from_phone"


class PhoneDidNotAnswer(RuntimeError):
    """The phone did not answer the media retry in time: worth another try
    later, so the route answers 504, never 410 (the client would remember
    the media as expired)."""

    code = "media_retry_no_answer"


class PhoneNotAsked(RuntimeError):
    """The request never left: the session stopped, or is not connected. That
    says nothing about the media, so the route answers 500, never the 410 of
    the expired link that led here."""


class RetriedUnreadable(RuntimeError):
    """The phone sent the media again but what was served cannot be opened
    with the message's key; the text keeps the cause, so the route answers
    410 as before."""

    code = "media_retry_unreadable"
    #: the file was whole (right size) but not under the message's key: asking
    #: the phone again cannot change that
    whole = False


#: the code of a stored message that has no media record (issue #1242)
DETAILS_MISSING_CODE = "media_details_missing"


def missing_record_answer(stored_message):
    """(HTTP status, body) for a download of a message with no media record.

    A message the store holds but whose media record it never kept (an old
    one of a history sync, which can carry the message without the key and path
    of its media) cannot be downloaded, and the phone cannot be asked for it: a
    retry needs the media key. That is 410 with a code, so the client says so and
    remembers the media as unavailable; a message the store does not know is
    still a plain 404 "media not found".
    """
    if isinstance(stored_message, dict) and stored_message.get("type") not in (None, "chat"):
        return 410, {"status": "error", "message": "media details not kept",
                     "code": DETAILS_MISSING_CODE}
    return 404, {"status": "error", "message": "media not found"}


def failure_code(error) -> str:
    """The code the client words its message by, or "" for any other fault."""
    return getattr(error, "code", "") if isinstance(
        error, (MediaGone, PhoneDidNotAnswer, RetriedUnreadable)) else ""


def is_expired_error(error) -> bool:
    text = _ADDRESS.sub("", str(error).lower())
    return _NO_CLIENT not in text and bool(EXPIRED_MARKS.search(text))


def parse_serialized(msgid: str):
    """'false_<chat>_<ID>[_author]' -> (from_me, chat, id, author), or None."""
    parts = (msgid or "").split("_")
    if len(parts) < 3 or parts[0] not in ("true", "false") or "@" not in parts[1]:
        return None
    author = parts[3] if len(parts) > 3 and "@" in parts[3] else ""
    return parts[0] == "true", parts[1], parts[2], author


def media_of(message):
    """The media sub-message (the one with `mediaKey`) or None."""
    for name in MEDIA_FIELDS:
        try:
            if message.HasField(name):
                media = getattr(message, name)
                if media.mediaKey:
                    return media
        except ValueError:
            continue
    return None


def retry_request(parsed, media_key: bytes) -> dict:
    """The body of `send_media_retry`."""
    from_me, chat, msg_id, author = parsed
    chat_jid = msgmap.jid_whatsmeow(chat)
    return {
        "chat": chat_jid, "id": msg_id, "from_me": from_me,
        "is_group": chat_jid.endswith("@g.us"),
        "sender": msgmap.jid_whatsmeow(author) if author else "",
        "media_key": base64.b64encode(media_key).decode(),
    }


def decrypt_request(event, media_key: bytes) -> dict:
    """The body of `decrypt_media_retry` for a `MediaRetryEv`."""
    has_error = event.HasField("Error")        # neonize's own MediaRetryError
    return {
        "media_key": base64.b64encode(media_key).decode(),
        "message_id": event.MessageID,
        "ciphertext": base64.b64encode(bytes(event.Ciphertext)).decode(),
        "iv": base64.b64encode(bytes(event.IV)).decode(),
        "has_error": has_error,
        "error_code": event.Error.Code if has_error else 0,
    }


def with_new_path(message, direct_path: str):
    """A copy of `message` pointing at `direct_path`; the old `URL` is cleared
    (whatsmeow downloads from it before it looks at the direct path)."""
    fresh = type(message)()
    fresh.CopyFrom(message)
    media = media_of(fresh)
    media.directPath = direct_path
    media.ClearField("URL")
    return fresh


def has_retry(client) -> bool:
    return callable(getattr(client, "send_media_retry", None)) and \
        callable(getattr(client, "decrypt_media_retry", None))


#: how long the build may take to fetch the re-uploaded file
RETRIED_TIMEOUT_MS = 120000
#: the message field of each kind `download_retried_media` knows
KINDS = {"imageMessage": "image", "videoMessage": "video", "ptvMessage": "video",
         "audioMessage": "audio", "documentMessage": "document",
         "stickerMessage": "sticker"}


def has_retried_download(client) -> bool:
    return callable(getattr(client, "download_retried_media", None))


def kind_of(message):
    """('image' | 'video' | ...) of the message's media, or None."""
    for name, kind in KINDS.items():
        try:
            if message.HasField(name) and getattr(message, name).mediaKey:
                return kind
        except ValueError:
            continue
    return None


def mms_type_of(message):
    """WhatsApp Web's mms-type for the media (WAWebMmsMediaTypes): a voice
    note is "ptt", not "audio"; a GIF "gif"; a video note "ptv"."""
    kind = kind_of(message)
    try:
        if kind == "audio" and message.audioMessage.PTT:
            return "ptt"
        if message.HasField("ptvMessage"):
            return "ptv"
        if kind == "video" and message.videoMessage.gifPlayback:
            return "gif"
    except (AttributeError, ValueError):
        pass
    return kind


def retried_request(message, direct_path: str, dest: str) -> dict:
    """The body of `download_retried_media`: the phone's new upload may encrypt
    to other bytes, so the build authenticates it by the media key's HMAC and
    the plaintext hash instead of the message's old `fileEncSHA256`."""
    media = media_of(message)
    b64 = lambda raw: base64.b64encode(bytes(raw)).decode()
    return {
        "direct_path": direct_path, "media_key": b64(media.mediaKey),
        "enc_sha256": b64(media.fileEncSHA256), "file_sha256": b64(media.fileSHA256),
        "kind": kind_of(message), "mms_type": mms_type_of(message),
        "file_length": int(getattr(media, "fileLength", 0) or 0),
        "dest": dest, "timeout_ms": RETRIED_TIMEOUT_MS,
    }


def describe_tries(tried) -> str:
    """One log line of what each host served (no key, no path, no JID)."""
    parts = []
    for t in tried or ():
        if "size" in t:
            parts.append("%s/%s size=%s expected=%s old_hash=%s text=%s head=%s (%s)" % (
                t.get("host"), t.get("mms_type"), t.get("size"), t.get("file_length"),
                t.get("old_enc_sha256"), t.get("looks_like_text"), t.get("head"),
                t.get("error")))
        else:
            parts.append("%s/%s %s" % (t.get("host"), t.get("mms_type"), t.get("error")))
    return "; ".join(parts) or "nothing tried"


def padded_size(file_length: int) -> int:
    """The size a host serves for a media of `file_length` bytes: AES-CBC pads
    to the next 16 (a full block more when already aligned), plus the 10-byte MAC."""
    return (int(file_length) // 16 + 1) * 16 + 10


def right_size_wrong_mac(answer) -> bool:
    """Did a host serve exactly the size the media should have, and still fail
    the HMAC? Then it is a whole file under a key the message does not hold
    (issue #1254), not a copy the phone was still writing: asking again would
    only wake the phone for the same answer."""
    for t in answer.get("tried") or ():
        length = t.get("file_length")
        if (length and t.get("size") == padded_size(length)
                and "hmac" in str(t.get("error")).lower()):
            return True
    return False


def served_unreadable(answer) -> bool:
    """Did a host serve a body that could not be opened (the answer's `tried`
    lists its size), as opposed to a download that failed on the way? Only the
    first is a re-upload the phone may have still been writing; the HMAC mark
    covers a build that does not list what it tried."""
    return any("size" in t for t in answer.get("tried") or ()) or         "invalid media hmac" in str(answer.get("error")).lower()


def fetch_retried(client, message, direct_path: str) -> bytes:
    """Downloads the re-uploaded media through the build's own call (blocking).
    The error text is kept: 'invalid media hmac' and the like answer 410. A body
    that cannot be opened is `RetriedUnreadable`; any other failure (a network
    fault) is a plain RuntimeError, which the route answers by its own text."""
    descriptor, dest = tempfile.mkstemp(prefix="winzapp-retry-")
    os.close(descriptor)
    try:
        request = retried_request(message, direct_path, dest)
        answer = client.download_retried_media(request)
        if answer.get("error"):
            log.info("media retry download failed: kind=%s mms=%s expected=%s; %s",
                     request["kind"], request["mms_type"], request["file_length"],
                     describe_tries(answer.get("tried")))
            if served_unreadable(answer):
                unreadable = RetriedUnreadable(answer["error"])
                unreadable.whole = right_size_wrong_mac(answer)
                raise unreadable
            raise RuntimeError(answer["error"])
        log.info("media retry download: %s bytes from %s as %s (key info %s)%s",
                 answer.get("size"), answer.get("host"), answer.get("mms_type"),
                 answer.get("app_info"),
                 "; before: " + describe_tries(answer["tried"]) if answer.get("tried") else "")
        with open(dest, "rb") as f:
            return f.read()
    finally:
        try:
            os.unlink(dest)
        except OSError:
            pass


class Answers:
    """The phone's answers by message id: `expect` before asking, `deliver` from
    neonize's thread (`MediaRetryEv`), read on a worker thread. Several may wait
    for the same message (one forward per target, a download at the same time):
    an answer is for all of them, and each forgets only its own wait."""

    def __init__(self):
        self._lock = threading.Lock()
        self._waiting = {}

    def expect(self, msg_id):
        slot = {"event": threading.Event(), "answer": None}
        with self._lock:
            self._waiting.setdefault(msg_id, []).append(slot)
        return slot

    def deliver(self, msg_id, answer):
        with self._lock:
            slots = [slot for slot in self._waiting.get(msg_id, ())
                     if not slot["event"].is_set()]
            for slot in slots:
                slot["answer"] = answer
                slot["event"].set()

    def forget(self, msg_id, slot):
        with self._lock:
            left = [other for other in self._waiting.pop(msg_id, ()) if other is not slot]
            if left:
                self._waiting[msg_id] = left

    def waiting(self, msg_id):
        with self._lock:
            return msg_id in self._waiting


def ask_phone(client, answers, parsed, media, timeout=TIMEOUT):
    """Asks the phone to upload the media again and returns the new direct path;
    raises `MediaGone` when it no longer has the file, RuntimeError when it did
    not answer or answered with a failure."""
    media_key = bytes(media.mediaKey)
    slot = answers.expect(parsed[2])
    try:
        sent = client.send_media_retry(retry_request(parsed, media_key))
        if sent.get("error"):
            raise PhoneNotAsked("media retry not sent (%s)" % (
                "session not running" if _NO_CLIENT in str(sent["error"]) else "refused"))
        if not slot["event"].wait(timeout):
            raise PhoneDidNotAnswer("the phone did not answer the media retry")
        opened = client.decrypt_media_retry(decrypt_request(slot["answer"], media_key))
    finally:
        answers.forget(parsed[2], slot)
    if opened.get("error"):
        raise RuntimeError("media retry answer could not be opened")
    result = opened.get("result")
    log.info("media retry answer: result=%s new_path=%s message_secret=%s same_id=%s fields=%s",
             result, bool(opened.get("direct_path")), opened.get("has_message_secret"),
             opened.get("stanza_matches"), opened.get("fields"))
    if result == "NOT_FOUND":
        raise MediaGone("404 not found: the phone no longer has this media")
    if result != "SUCCESS" or not opened.get("direct_path"):
        raise RuntimeError("media retry failed (%s)" % result)
    return opened["direct_path"]


async def _ask(loop, s, answers, parsed, media, error, timeout):
    """`ask_phone` on a worker thread. A failure that is not the phone's own
    "gone" or "no answer", nor a session that is not there to ask, gives up with
    the download's original `error`."""
    try:
        return await loop.run_in_executor(
            None, ask_phone, s.client, answers, parsed, media, timeout)
    except MediaGone:
        raise
    except (PhoneDidNotAnswer, PhoneNotAsked) as retry_error:
        log.info("media retry gave up: %s", retry_error)
        raise
    except Exception as retry_error:
        log.info("media retry gave up: %s", retry_error)
        if s.client is None or _NO_CLIENT in str(retry_error).lower():
            raise PhoneNotAsked("the session stopped during the media retry") from error
        raise error


async def download_async(s, message, msgid, download):
    """`await download(message)`; when it fails with an expired link, asks the
    phone for the media again (session `s`) and downloads from the new path.
    `download` is a coroutine function taking the message."""
    try:
        return await download(message)
    except Exception as error:
        return await recover_async(s, message, msgid, download, error)


async def recover_async(s, message, msgid, download, error):
    """The part of `download_async` after a download that failed with `error`:
    raises it when the phone cannot be asked."""
    answers = getattr(s, "media_retries", None)
    parsed = parse_serialized(msgid)
    media = media_of(message)
    if answers is None or parsed is None or media is None or not is_expired_error(error):
        raise error
    if s.client is None:
        raise PhoneNotAsked("the session stopped before the media retry") from error
    if not has_retry(s.client):
        raise error
    log.info("media retry: asking the phone")
    started = _clock()
    loop = asyncio.get_running_loop()
    path = await _ask(loop, s, answers, parsed, media, error, TIMEOUT)
    if has_retried_download(s.client):
        try:
            return await loop.run_in_executor(
                None, fetch_retried, s.client, message, path)
        except RetriedUnreadable as unreadable:
            if unreadable.whole:
                log.info("media retry: the re-upload has the right size but not "
                         "the message's key; not asking again")
                raise
            # WhatsApp Web asks once more when the re-upload does not match
            # (WAWebMediaMmsV4Download, isFinalRmrRetry): the phone may
            # have served a copy it was still writing. Then it gives up.
            left = BUDGET - (_clock() - started)
            if left < MIN_SECOND_ASK:
                log.info("media retry: the re-upload could not be opened; "
                         "no time left to ask once more")
                raise
            log.info("media retry: the re-upload could not be opened; asking once more")
            path = await _ask(loop, s, answers, parsed, media, error, min(TIMEOUT, left))
            return await loop.run_in_executor(
                None, fetch_retried, s.client, message, path)
    return await download(with_new_path(message, path))


def register_events(cli, s):
    """Wires the phone's answer (`MediaRetryEv`, neonize's own event) to the
    session `s` and creates `s.media_retries`. Called on neonize's thread."""
    import neonize.events as nev

    s.media_retries = Answers()
    if not hasattr(nev, "MediaRetryEv"):
        return

    @cli.event(nev.MediaRetryEv)
    def _media_retry(c, e):
        try:
            s.media_retries.deliver(e.MessageID, e)
        except Exception:
            log.exception("media retry answer")
