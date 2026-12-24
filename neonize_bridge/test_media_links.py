"""A forward never points to a file WhatsApp's server no longer has."""
import asyncio
from types import SimpleNamespace as N

import media_links
import media_retry
import msgmap
import pytest
import sticker_files
from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message

SERIAL = "false_1@g.us_MID_2@lid"
GONE = RuntimeError("download failed with status code 403")
FIELDS = ["imageMessage", "videoMessage", "audioMessage", "documentMessage"]


def _media(field="videoMessage", **extra):
    message = Message()
    media = getattr(message, field)
    media.URL, media.directPath = "https://mmg/old", "/v/old.enc?oe=1"
    media.mediaKey, media.fileEncSHA256, media.fileSHA256 = b"o" * 32, b"e" * 32, b"s" * 32
    media.contextInfo.isForwarded = True
    for name, value in extra.items():
        setattr(media, name, value)
    return message


class _Client:
    def __init__(self, download=GONE):
        self.download, self.downloads, self.uploads = download, 0, []

    def download_any(self, message):
        self.downloads += 1
        if isinstance(self.download, Exception):
            raise self.download
        return self.download

    def upload(self, data, kind):
        self.uploads.append((data, kind.name))
        return N(url="https://mmg/new", DirectPath="/v/new.enc", MediaKey=b"n" * 32,
                 FileEncSHA256=b"E" * 32, FileSHA256=b"S" * 32, FileLength=len(data))


@pytest.fixture
def phone(monkeypatch):
    """The account's phone: `answer` is the file, or why there is none."""
    phone = N(asked=[], answer=b"from the phone")

    async def ask(s, message, serialized, download, error):
        phone.asked.append(serialized)
        if isinstance(phone.answer, Exception):
            raise phone.answer
        return phone.answer
    monkeypatch.setattr(media_retry, "recover_async", ask)
    return phone


def _ready(s, message, serialized=SERIAL, **options):
    async def in_thread(function, *args):
        return function(*args)
    return asyncio.run(media_links.ready_to_forward(
        s, message, serialized, in_thread, **options))


def _server(monkeypatch, has_it):
    monkeypatch.setattr(media_links, "served", lambda *a: has_it)


def test_a_file_still_on_the_server_goes_as_it_is_and_is_not_downloaded(monkeypatch, phone):
    _server(monkeypatch, True)
    s, message = N(client=_Client()), _media()
    before = message.SerializeToString()
    assert _ready(s, message).SerializeToString() == before
    assert s.client.downloads == 0 and phone.asked == []


@pytest.mark.parametrize("field,kind", list(zip(FIELDS, [
    "MediaImage", "MediaVideo", "MediaAudio", "MediaDocument"])))
def test_a_file_that_is_gone_comes_from_the_phone_and_is_uploaded(
        monkeypatch, phone, field, kind):
    _server(monkeypatch, False)
    s = N(client=_Client())
    media = getattr(_ready(s, _media(field, mimetype="x/y")), field)
    assert phone.asked == [SERIAL] and s.client.uploads == [(b"from the phone", kind)]
    assert (media.URL, media.directPath) == ("https://mmg/new", "/v/new.enc")
    assert (media.mediaKey, media.fileEncSHA256) == (b"n" * 32, b"E" * 32)
    assert media.mimetype == "x/y" and media.contextInfo.isForwarded


def test_what_was_computed_with_the_old_key_does_not_go_with_the_new_one(monkeypatch, phone):
    _server(monkeypatch, False)
    message = _media(streamingSidecar=b"old", thumbnailDirectPath="/v/thumb", caption="oi",
                     JPEGThumbnail=b"jpg", seconds=9)
    video = _ready(N(client=_Client()), message).videoMessage
    assert not video.streamingSidecar and not video.thumbnailDirectPath
    assert (video.caption, video.JPEGThumbnail, video.seconds) == ("oi", b"jpg", 9)


def test_the_other_targets_reuse_the_upload_with_their_own_marks(monkeypatch, phone):
    _server(monkeypatch, False)
    s = N(client=_Client())
    _ready(s, _media("audioMessage", PTT=True))
    second = _ready(s, _media("audioMessage", PTT=False, streamingSidecar=b"old")).audioMessage
    assert len(phone.asked) == len(s.client.uploads) == 1
    assert second.directPath == "/v/new.enc" and second.mediaKey == b"n" * 32
    assert not second.PTT and not second.streamingSidecar


def _copied(data):
    import base64
    import hashlib
    return (_media("audioMessage", fileSHA256=hashlib.sha256(data).digest()),
            base64.b64encode(data).decode())


def test_a_copy_of_the_client_is_wanted_only_when_the_file_is_gone(monkeypatch, phone):
    s = N(client=_Client())
    _server(monkeypatch, True)
    _ready(s, _media(), offered=True)
    _server(monkeypatch, False)
    with pytest.raises(media_links.CopyWanted):
        _ready(s, _media(), offered=True)
    assert phone.asked == [] and s.client.downloads == 0


def test_the_clients_copy_is_uploaded_and_the_phone_is_left_alone(monkeypatch, phone):
    _server(monkeypatch, False)
    s, (message, copy) = N(client=_Client()), _copied(b"kept here")
    audio = _ready(s, message, copy=copy).audioMessage
    assert s.client.uploads == [(b"kept here", "MediaAudio")] and phone.asked == []
    assert audio.directPath == "/v/new.enc"
    # the next target needs no copy: the upload is remembered
    again = _ready(s, _media("audioMessage"), offered=True).audioMessage
    assert again.directPath == "/v/new.enc" and len(s.client.uploads) == 1


@pytest.mark.parametrize("copy", ["b3V0cm8=", "not base64!"])
def test_a_copy_that_is_not_the_messages_file_is_never_sent(monkeypatch, phone, copy):
    _server(monkeypatch, False)
    s = N(client=_Client())
    _ready(s, _copied(b"kept here")[0], copy=copy)
    assert [data for data, _ in s.client.uploads] == [b"from the phone"]


def test_a_remembered_upload_is_dropped_after_a_while(monkeypatch, phone):
    _server(monkeypatch, False)
    s, now = N(client=_Client()), [1000.0]
    monkeypatch.setattr(media_links.time, "monotonic", lambda: now[0])
    _ready(s, _media())
    now[0] += media_links.KEPT_SECONDS + 1
    _ready(s, _media())
    assert len(phone.asked) == 2


def test_remembered_uploads_are_bounded_and_drop_the_oldest(monkeypatch, phone):
    _server(monkeypatch, False)
    s = N(client=_Client())
    for n in range(media_links.KEPT + 5):
        _ready(s, _media(), f"id{n}")
    kept = list(s.media_uploaded_again)
    assert len(kept) == media_links.KEPT and kept[0] == "id5"


def test_a_server_that_could_not_be_asked_does_not_stop_a_good_file(monkeypatch, phone):
    _server(monkeypatch, False)
    s = N(client=_Client(download=b"still there"))
    assert _ready(s, _media()).videoMessage.directPath.startswith("/v/old")
    assert phone.asked == [] and s.client.uploads == []


def test_a_network_failure_is_raised_and_the_phone_is_left_alone(monkeypatch, phone):
    _server(monkeypatch, False)
    with pytest.raises(RuntimeError, match="timeout"):
        _ready(N(client=_Client(download=RuntimeError("i/o timeout"))), _media())
    assert phone.asked == []


def test_texts_and_a_channels_plain_media_are_left_alone(monkeypatch, phone):
    monkeypatch.setattr(media_links, "served", lambda *a: 1 / 0)
    plain = _media()
    plain.videoMessage.ClearField("mediaKey")
    for message in (Message(conversation="oi"), plain):
        assert _ready(N(client=_Client()), message) is message
    # a channel's file was uploaded a moment ago (forwarding.reupload_forward)
    assert _ready(N(client=_Client()), _media(), "false_1@newsletter_MID").HasField("videoMessage")


def test_a_sticker_goes_through_the_check_of_the_stickers(monkeypatch):
    seen = []

    async def ready(s, sticker, serialized, in_thread):
        seen.append((sticker.directPath, serialized))
    monkeypatch.setattr(sticker_files, "ready_to_send", ready)
    _ready(N(client=_Client()), _media("stickerMessage"))
    assert seen == [("/v/old.enc?oe=1", SERIAL)]


def _caused(error, cause):
    error.__cause__ = cause
    return error


@pytest.mark.parametrize("error,answer", [
    (media_retry.MediaGone("404 not found"), (410, "media_gone_from_phone")),
    (media_retry.PhoneDidNotAnswer("no answer"), (504, "media_retry_no_answer")),
    (media_retry.RetriedUnreadable("invalid media hmac"), (410, "media_retry_unreadable")),
    (_caused(sticker_files.Unsendable("404 not found: gone"), media_retry.MediaGone("404")),
     (410, "media_gone_from_phone")),
    (GONE, (410, "")),          # the phone was never asked: nothing is claimed about it
    (RuntimeError("i/o timeout"), (500, "")),
])
def test_the_refusal_says_only_what_is_known(error, answer):
    assert media_links.refusal(error) == answer


class _Answer:
    def __init__(self, status):
        self.status_code, self.closed = status, False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True


@pytest.mark.parametrize("status,has_it", [(200, True), (403, False), (404, False), (410, False)])
def test_the_server_is_asked_the_way_the_file_is_downloaded(status, has_it):
    calls, answer = [], _Answer(status)
    media = _media("audioMessage").audioMessage
    client = N(media_conn=lambda: {"hosts": ["host.example"]})

    def get(url, **options):
        calls.append((url, options))
        return answer
    assert media_links.served(client, "audioMessage", media, get) is has_it
    ((url, options),) = calls
    assert url.startswith("https://host.example/v/old.enc?oe=1&hash=ZWVl")
    assert url.endswith("&mms-type=audio&__wa-mms=")
    # only the headers are read, and the connection is given back
    assert options["stream"] and options["timeout"] and answer.closed


def test_a_server_out_of_reach_is_not_an_answer():
    def get(*_, **__):
        raise OSError("unreachable")
    assert media_links.served(_Client(), "videoMessage", _media().videoMessage, get) is False


def test_every_kind_of_media_the_bridge_knows_can_be_checked():
    assert set(media_links.MMS) == set(msgmap.MEDIA_KINDS)


def test_a_dead_link_is_downloaded_once_before_the_phone_is_asked(monkeypatch):
    """The real media retry: it does not try the dead link a second time."""
    _server(monkeypatch, False)
    monkeypatch.setattr(media_retry, "has_retry", lambda client: True)
    monkeypatch.setattr(media_retry, "has_retried_download", lambda client: True)
    monkeypatch.setattr(media_retry, "ask_phone", lambda *a: "/v/again")
    monkeypatch.setattr(media_retry, "fetch_retried", lambda *a: b"from the phone")
    s = N(client=_Client(), media_retries=media_retry.Answers())
    _ready(s, _media())
    assert s.client.downloads == 1 and s.client.uploads[0][0] == b"from the phone"


def test_the_other_targets_of_a_sticker_reuse_its_upload(monkeypatch, phone):
    """One that expired woke the phone once for each target."""
    phone.answer = b"RIFF\0\0\0\0WEBPVP8X\0\0\0\0\x02"
    s = N(client=_Client())
    first = _ready(s, _media("stickerMessage")).stickerMessage
    second = _ready(s, _media("stickerMessage")).stickerMessage
    assert len(phone.asked) == len(s.client.uploads) == 1
    for sticker in (first, second):
        assert sticker.directPath == "/v/new.enc" and sticker.isAnimated


def test_a_sticker_whose_link_works_is_not_remembered(monkeypatch, phone):
    s = N(client=_Client(download=b"still there"))
    _ready(s, _media("stickerMessage"))
    assert phone.asked == [] and not s.media_uploaded_again
