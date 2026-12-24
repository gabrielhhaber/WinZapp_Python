"""Muse: the missing secret is downloaded and the send repeated; a spoken reply
has a media record (muse.py)."""
import base64
import json

import pytest

import muse
from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message

REFUSED = "no active WASA root secret for 1@bot"


class _Client:
    """Sends only once `holder` was downloaded."""

    def __init__(self, holder=None, error=REFUSED):
        self.holder, self.error, self.sent, self.fetched = holder, error, 0, []

    def send_message(self, to, message):
        if self.holder in self.fetched:
            self.sent += 1
            return "sent"
        raise RuntimeError(self.error)

    def fetch(self, name):
        self.fetched.append(name)


def _installed(client):
    muse.install(client, client.fetch)
    return client


def test_the_secret_is_downloaded_and_the_message_goes_once():
    client = _installed(_Client("regular_high"))
    assert client.send_message("muse", "hi") == "sent"
    assert client.sent == 1
    assert client.fetched == ["regular_low", "regular_high"]     # stops where it was found


def test_any_other_error_is_never_sent_again():
    client = _installed(_Client(error="timed out"))
    with pytest.raises(RuntimeError, match="timed out"):
        client.send_message("muse", "hi")
    assert client.fetched == []


def test_an_error_after_the_secret_arrived_is_not_retried():
    calls = []

    def send():
        calls.append(1)
        raise RuntimeError(REFUSED if len(calls) == 1 else "timed out")
    with pytest.raises(RuntimeError, match="timed out"):
        muse.SecretRecovery(lambda name: None).retry(send, RuntimeError(REFUSED))
    assert len(calls) == 2


def test_a_walk_that_found_nothing_is_not_repeated_at_every_message():
    client = _installed(_Client())
    for _ in range(3):
        with pytest.raises(RuntimeError, match="WASA"):
            client.send_message("muse", "hi")
    assert client.fetched == list(muse.COLLECTIONS)


def test_a_collection_that_fails_does_not_stop_the_walk():
    client = _Client("regular")

    def fetch(name):
        client.fetched.append(name)
        if name == "regular_low":
            raise RuntimeError("mismatching LTHash")
    muse.install(client, fetch)
    assert client.send_message("muse", "hi") == "sent"


def test_no_download_starts_when_the_client_is_about_to_give_up():
    now, fetched = [0.0], []

    def fetch(name):
        fetched.append(name)
        now[0] += 10

    def send():
        raise RuntimeError(REFUSED)
    recovery = muse.SecretRecovery(fetch, clock=lambda: now[0])
    with pytest.raises(RuntimeError):
        recovery.retry(send, RuntimeError(REFUSED))
    assert len(fetched) == 2
    for _ in range(4):          # each message goes on from there, then it rests
        with pytest.raises(RuntimeError):
            recovery.retry(send, RuntimeError(REFUSED))
    assert fetched == list(muse.COLLECTIONS)


def _reply(**changes):
    media = {"media_type": "audio", "mime_type": "audio/mpeg", "direct_path": "/v/t62/x",
             "media_key_b64": base64.b64encode(b"k" * 32).decode(),
             "file_sha256_b64": base64.b64encode(b"s" * 32).decode(),
             "file_enc_sha256_b64": base64.b64encode(b"e" * 32).decode(),
             "file_length": 4096, "seconds": 12, "media_key_timestamp_ms": 1798114612000}
    media.update(changes)
    return {"type": "rich_response", "unifiedResponse": {"passthrough_payload": {
        "jarvis_envelope": json.dumps({"file_metadata": {"a": {"encrypted_media": media}}})}}}


def test_a_spoken_reply_has_the_record_of_an_audio():
    audio = Message.FromString(muse.audio_record(_reply())).audioMessage
    assert audio.directPath == "/v/t62/x" and audio.mimetype == "audio/mpeg"
    assert audio.mediaKey == b"k" * 32 and audio.fileEncSHA256 == b"e" * 32
    assert (audio.fileLength, audio.seconds, audio.mediaKeyTimestamp) == (4096, 12, 1798114612)


@pytest.mark.parametrize("wpp", [
    None, {}, {"unifiedResponse": None}, {"unifiedResponse": {"passthrough_payload": {}}},
    {"unifiedResponse": {"passthrough_payload": {"jarvis_envelope": "not json"}}},
    {"unifiedResponse": {"passthrough_payload": {"jarvis_envelope": "[]"}}},
    _reply(media_type="image"), _reply(media_key_b64="*"), _reply(direct_path="")])
def test_a_reply_without_a_usable_audio_has_no_record(wpp):
    assert muse.audio_record(wpp) is None
