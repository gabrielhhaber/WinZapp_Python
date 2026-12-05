"""Optional download of the old WhatsApp sounds (2016): a fake archive.org
serving a zip with range requests; no real network."""
import hashlib
import io
import os
import zipfile

import pytest

from core import classic_sounds_download as dl

DATA = {
    "res/raw/incomingshort.m4a": b"A" * 700,
    "res/raw/voice_note_start.wav": b"B" * 900,
    "res/raw/voice_note_stop.wav": b"C" * 800,
    "res/raw/voice_note_error.wav": b"D" * 600,
}


def _zip(data=DATA, extra=True):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        if extra:
            for i in range(300):
                z.writestr(f"res/other/file{i}.bin", b"x" * 50)
        for name, content in data.items():
            z.writestr(name, content)
    return buf.getvalue()


@pytest.fixture(autouse=True)
def pinned(monkeypatch):
    entries = {k: (k.rsplit("/", 1)[1], len(v), hashlib.sha256(v).hexdigest())
               for k, v in DATA.items()}
    monkeypatch.setattr(dl, "ENTRIES", entries)


class Resp:
    def __init__(self, status, headers=None, content=b""):
        self.status_code, self.headers, self.content = status, headers or {}, content

    def close(self):
        pass


class FakeSession:
    """archive.org answers 302 to a data node; the node answers ranges."""

    def __init__(self, body, node="https://dn1.ca.archive.org/x.apk", redirect=True):
        self.body, self.node, self.redirect = body, node, redirect
        self.calls = []

    def get(self, url, headers=None, allow_redirects=True, **kw):
        self.calls.append(url)
        assert allow_redirects is False
        if url == dl.APK_URL and self.redirect:
            return Resp(302, {"Location": self.node})
        start, end = headers["Range"].split("=")[1].split("-")
        start, end = int(start), min(int(end), len(self.body) - 1)
        return Resp(206, {"Content-Range": f"bytes {start}-{end}/{len(self.body)}"},
                    self.body[start:end + 1])


def _files(folder):
    return sorted(os.listdir(folder))


def test_success_writes_only_the_four_files_in_classic(tmp_path):
    other = tmp_path / "message_current.ogg"
    other.write_bytes(b"keep")
    dl.download_classic_sounds(str(tmp_path), FakeSession(_zip()))
    assert _files(tmp_path / "classic") == sorted(n for n, _s, _d in dl.ENTRIES.values())
    assert other.read_bytes() == b"keep"
    assert (tmp_path / "classic" / "incomingshort.m4a").read_bytes() == b"A" * 700


def test_a_big_apk_is_not_downloaded(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("classes.dex", os.urandom(3 * 1024 * 1024))
        for name, content in DATA.items():
            z.writestr(name, content)
        for i in range(300):
            z.writestr(f"res/other/file{i}.bin", b"x" * 50)
    session = FakeSession(buf.getvalue())
    sent = []
    real = session.get

    def counting(url, headers=None, **kw):
        r = real(url, headers=headers, **kw)
        sent.append(len(r.content))
        return r
    session.get = counting
    dl.download_classic_sounds(str(tmp_path), session)
    assert sum(sent) < 400 * 1024
    assert len(_files(tmp_path / "classic")) == 4


def test_works_without_a_redirect(tmp_path):
    dl.download_classic_sounds(str(tmp_path), FakeSession(_zip(), redirect=False))
    assert len(_files(tmp_path / "classic")) == 4


@pytest.mark.parametrize("node", [
    "https://evil.example.com/x.apk",
    "https://archive.org.evil.com/x.apk",
    "http://dn1.ca.archive.org/x.apk",
    "https://notarchive.org/x.apk",
])
def test_a_redirect_to_another_host_is_refused(tmp_path, node):
    with pytest.raises(dl.DownloadError) as err:
        dl.download_classic_sounds(str(tmp_path), FakeSession(_zip(), node=node))
    assert err.value.kind == dl.NETWORK
    assert not (tmp_path / "classic").exists() or _files(tmp_path / "classic") == []


def test_a_wrong_digest_writes_nothing(tmp_path):
    bad = dict(DATA)
    bad["res/raw/voice_note_stop.wav"] = b"X" * 800  # same size, other bytes
    with pytest.raises(dl.DownloadError) as err:
        dl.download_classic_sounds(str(tmp_path), FakeSession(_zip(bad)))
    assert err.value.kind == dl.VERIFY
    assert _files(tmp_path / "classic") == []


def test_a_missing_entry_or_wrong_size_writes_nothing(tmp_path):
    missing = {k: v for k, v in DATA.items() if "start" not in k}
    with pytest.raises(dl.DownloadError) as err:
        dl.download_classic_sounds(str(tmp_path), FakeSession(_zip(missing)))
    assert err.value.kind == dl.VERIFY
    short = dict(DATA)
    short["res/raw/incomingshort.m4a"] = b"A" * 10
    with pytest.raises(dl.DownloadError):
        dl.download_classic_sounds(str(tmp_path), FakeSession(_zip(short)))
    assert _files(tmp_path / "classic") == []


def test_not_a_zip_is_a_verify_error(tmp_path):
    with pytest.raises(dl.DownloadError) as err:
        dl.download_classic_sounds(str(tmp_path), FakeSession(b"not a zip" * 1000))
    assert err.value.kind == dl.VERIFY


def test_network_failure_is_a_network_error(tmp_path):
    class Down:
        def get(self, *a, **k):
            raise ConnectionError("offline")
    with pytest.raises(dl.DownloadError) as err:
        dl.download_classic_sounds(str(tmp_path), Down())
    assert err.value.kind == dl.NETWORK
    assert _files(tmp_path / "classic") == []


def test_an_unwritable_folder_fails_before_any_transfer(tmp_path):
    blocker = tmp_path / "default"
    blocker.write_text("a file, not a folder")  # makedirs under it fails
    session = FakeSession(_zip())
    with pytest.raises(dl.DownloadError) as err:
        dl.download_classic_sounds(str(blocker), session)
    assert err.value.kind == dl.WRITE
    assert session.calls == []


def test_a_failed_move_leaves_no_temporary_files(tmp_path, monkeypatch):
    real = os.replace
    count = {"n": 0}

    def flaky(a, b):
        count["n"] += 1
        if count["n"] == 3:
            raise PermissionError("denied")
        return real(a, b)
    monkeypatch.setattr(dl.os, "replace", flaky)
    files = dl.fetch_entries(FakeSession(_zip()))
    with pytest.raises(dl.DownloadError) as err:
        dl.install(str(tmp_path), files)
    assert err.value.kind == dl.WRITE
    assert not [n for n in os.listdir(tmp_path / "classic") if n.endswith(".tmp")]


def test_transfer_larger_than_expected_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "MAX_TOTAL_BYTES", 10)
    with pytest.raises(dl.DownloadError) as err:
        dl.download_classic_sounds(str(tmp_path), FakeSession(_zip()))
    assert err.value.kind == dl.NETWORK


def test_the_pinned_apk_url_is_the_allowed_host():
    assert dl.host_allowed(dl.APK_URL)
    assert dl.host_allowed("https://dn710604.ca.archive.org/0/items/x/y.apk")
    assert not dl.host_allowed("https://archive.org.evil.com/")
