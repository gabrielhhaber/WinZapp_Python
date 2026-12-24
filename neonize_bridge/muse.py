"""Muse, Meta AI's own chat (an `@bot` address), on the bridge's side.

Sending. whatsmeow encrypts a message to Muse with a "WASA root secret" that
the phone shares through the app state (index `wasa_root_secret`), and stores it
only when that entry goes by. An account paired before the engine knew the entry
already had it synced: the state never repeats it, the secret stays missing and
every message is refused with MISSING_SECRET. `install` wraps `send_message`:
on that refusal, which happens while encrypting and so before anything leaves,
the state collections are downloaded again, one by one, until the send goes
through. The collection that holds the entry is not documented, hence the walk;
each one is the same full download `repair_collection` already does.

Audio. A spoken reply is not an audio message: it is a rich response whose
`unifiedResponse` carries a JSON envelope with the file's CDN path and key.
`audio_record` turns it into the media record of an ordinary audio, so
get-media-by-message downloads it like any other, also for the replies stored
before this existed.

Tested in test_muse.py. Nothing here logs a JID, a key or a text.
"""
import base64
import json
import logging
import threading
import time

log = logging.getLogger("bridge")

#: whatsmeow's refusal (msgsecret.go, encryptWASAMessage)
MISSING_SECRET = "no active WASA root secret"
#: every app-state collection, the ones that carry chat and account actions first
COLLECTIONS = ("regular_low", "regular_high", "regular",
               "critical_unblock_low", "critical_block")
#: the client gives a send 25 s: no other download starts after this many
BUDGET = 15.0
#: seconds before the state is downloaded again after a walk that found nothing
COOLDOWN = 600.0


def is_missing_secret(error) -> bool:
    return MISSING_SECRET in str(error)


class SecretRecovery:
    """One walk through the collections at a time, and none for a while after
    one that did not bring the secret."""

    def __init__(self, fetch, clock=time.monotonic):
        self._fetch, self._clock = fetch, clock
        self._lock = threading.Lock()
        self._failed_at = None
        self._next = 0          # where a walk the budget cut short goes on

    def retry(self, send, refusal):
        """The answer of `send()` once the secret is here; raises `refusal` when
        no collection brought it, and any other error of `send` as it is."""
        with self._lock:
            try:
                return send()       # another send may have recovered it meanwhile
            except Exception as error:
                if not is_missing_secret(error):
                    raise
            start = self._clock()
            if self._failed_at is not None and start - self._failed_at < COOLDOWN:
                raise refusal
            while self._next < len(COLLECTIONS):
                if self._clock() - start > BUDGET:
                    log.info("muse: secret not found yet, the next message looks further")
                    raise refusal
                name = COLLECTIONS[self._next]
                self._next += 1
                try:
                    self._fetch(name)
                except Exception as error:
                    log.warning("muse: state %s not downloaded: %s", name, type(error).__name__)
                    continue
                try:
                    response = send()
                except Exception as error:
                    if not is_missing_secret(error):
                        raise
                    continue
                self._next = 0
                log.info("muse: secret recovered from state %s", name)
                return response
            self._next, self._failed_at = 0, self._clock()
            log.warning("muse: no state collection brought the secret")
            raise refusal


def install(client, repair):
    """Wrap `client.send_message` (after chat_timers.install). `repair(name)`
    downloads one collection whole."""
    original = getattr(client, "send_message", None)
    if original is None:        # a client that sends nothing (a test's stand-in)
        return
    recovery = SecretRecovery(repair)

    def send_message(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        except Exception as error:
            if not is_missing_secret(error):
                raise
            return recovery.retry(lambda: original(*args, **kwargs), error)

    client.send_message = send_message


def _audio_of(wpp):
    """The `encrypted_media` of the first audio in a stored reply, or None."""
    unified = (wpp or {}).get("unifiedResponse")
    payload = unified.get("passthrough_payload") if isinstance(unified, dict) else None
    envelope = payload.get("jarvis_envelope") if isinstance(payload, dict) else None
    try:
        files = json.loads(envelope).get("file_metadata")
    except (TypeError, ValueError, AttributeError):
        return None
    for item in files.values() if isinstance(files, dict) else ():
        media = item.get("encrypted_media") if isinstance(item, dict) else None
        if isinstance(media, dict) and media.get("media_type") == "audio":
            return media
    return None


def audio_record(wpp):
    """The media record (serialized Message) of the audio of a stored Muse
    reply `wpp`, or None when it has none that can be downloaded."""
    media = _audio_of(wpp)
    if media is None:
        return None
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import AudioMessage, Message
    try:
        audio = AudioMessage(
            directPath=media["direct_path"], mimetype=media.get("mime_type") or "audio/mpeg",
            mediaKey=base64.b64decode(media["media_key_b64"], validate=True),
            fileSHA256=base64.b64decode(media["file_sha256_b64"], validate=True),
            fileEncSHA256=base64.b64decode(media["file_enc_sha256_b64"], validate=True),
            fileLength=int(media.get("file_length") or 0),
            seconds=int(media.get("seconds") or 0),
            mediaKeyTimestamp=int(media.get("media_key_timestamp_ms") or 0) // 1000)
    except (KeyError, TypeError, ValueError):
        return None
    if not (audio.directPath and audio.mediaKey):
        return None
    return Message(audioMessage=audio).SerializeToString()
