"""Optional download of the old WhatsApp sounds (2016).

The four sound files are not bundled. When the user turns the option on
without them, this module reads just those files out of the WhatsApp 2.16.318
APK (a zip) with HTTP range requests, checks them against the SHA-256 digests
pinned below (the ones in sounds/default/classic/SOURCE.md, where the
provenance is documented) and puts them in the default pack's classic/ folder.

Nothing from the APK is executed or unpacked beyond the four named entries.
The APK as a whole is never saved. Any failure leaves the folder as it was.

Network rules:
* https only, and only archive.org or a host under it (the item is served
  from a data node of archive.org after one redirect, whose name changes);
* at most one redirect hop chain of MAX_REDIRECTS, each re-checked;
* every byte that is kept is checked by SHA-256, which is the real guarantee.
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import tempfile
import zipfile
from typing import Callable, Optional
from urllib.parse import urljoin, urlsplit

log = logging.getLogger(__name__)

APK_URL = "https://archive.org/download/WhatsApp2.16.318/WhatsApp_2.16.318.apk"
CLASSIC_FOLDER = "classic"
MAX_REDIRECTS = 3
TIMEOUT_SECONDS = 30
#: Range reads are done in blocks of this size and cached, so the zip's
#: directory costs a handful of requests rather than hundreds.
BLOCK = 64 * 1024
#: Refuse anything that makes the transfer larger than expected.
MAX_TOTAL_BYTES = 2 * 1024 * 1024

#: entry in the APK -> (file name here, size, sha256)
ENTRIES: dict[str, tuple[str, int, str]] = {
    "res/raw/incomingshort.m4a": (
        "incomingshort.m4a", 7519,
        "eba82c7a630c6b8e60e4cdf055df6c92407f662c5c174cae49a50ccc968713e8"),
    "res/raw/voice_note_start.wav": (
        "voice_note_start.wav", 33660,
        "cc41879369bdb9d3991f55ed95b875d8a7fa5a9ce1620c2bcf0c43803e9b92cb"),
    "res/raw/voice_note_stop.wav": (
        "voice_note_stop.wav", 26932,
        "260929115102d29760c8f8b60f2cb87f715b2ac2779303fbab4cc84134b17589"),
    "res/raw/voice_note_error.wav": (
        "voice_note_error.wav", 39546,
        "6f0763510a5bee1f549e05a9c126e280cd7415b6cdacd51b186776899e1f9f68"),
}

NETWORK = "network"
VERIFY = "verify"
WRITE = "write"


class DownloadError(Exception):
    """kind is NETWORK, VERIFY or WRITE."""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail}")
        self.kind = kind
        self.detail = detail


def host_allowed(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and (host == "archive.org" or host.endswith(".archive.org"))


def _default_session():
    from core import tls_trust
    return tls_trust.create_session()


def resolve_url(session, url: str = APK_URL) -> str:
    """Follow the redirects by hand, checking every host, and return the final
    URL that answers a range request."""
    for _ in range(MAX_REDIRECTS + 1):
        if not host_allowed(url):
            raise DownloadError(NETWORK, "host not allowed")
        resp = session.get(url, headers={"Range": "bytes=0-0"}, allow_redirects=False,
                           timeout=TIMEOUT_SECONDS, stream=True)
        try:
            if resp.status_code in (301, 302, 303, 307, 308):
                url = urljoin(url, resp.headers.get("Location", ""))
                continue
            if resp.status_code != 206:
                raise DownloadError(NETWORK, f"status {resp.status_code}")
            return url
        finally:
            resp.close()
    raise DownloadError(NETWORK, "too many redirects")


class RangeFile(io.RawIOBase):
    """Read-only seekable file over HTTP range requests, with a block cache."""

    def __init__(self, session, url: str, size: int):
        self._s, self._url, self._size = session, url, size
        self._pos = 0
        self._cache: dict[int, bytes] = {}
        self.transferred = 0

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self._pos

    def seek(self, offset, whence=0):
        base = (0, self._pos, self._size)[whence]
        self._pos = max(0, base + offset)
        return self._pos

    def _block(self, index: int) -> bytes:
        if index in self._cache:
            return self._cache[index]
        start = index * BLOCK
        end = min(start + BLOCK, self._size) - 1
        if self.transferred + (end - start + 1) > MAX_TOTAL_BYTES:
            raise DownloadError(NETWORK, "transfer larger than expected")
        resp = self._s.get(self._url, headers={"Range": f"bytes={start}-{end}"},
                           allow_redirects=False, timeout=TIMEOUT_SECONDS)
        if resp.status_code != 206 or len(resp.content) != end - start + 1:
            raise DownloadError(NETWORK, f"range status {resp.status_code}")
        self.transferred += len(resp.content)
        self._cache[index] = resp.content
        return resp.content

    def readinto(self, buffer):
        want = min(len(buffer), self._size - self._pos)
        if want <= 0:
            return 0
        out = bytearray()
        pos = self._pos
        while len(out) < want:
            block = self._block(pos // BLOCK)
            offset = pos % BLOCK
            chunk = block[offset:offset + want - len(out)]
            if not chunk:
                break
            out += chunk
            pos += len(chunk)
        buffer[:len(out)] = out
        self._pos = pos
        return len(out)


def _total_size(session, url: str) -> int:
    resp = session.get(url, headers={"Range": "bytes=0-0"}, allow_redirects=False,
                       timeout=TIMEOUT_SECONDS, stream=True)
    try:
        rng = resp.headers.get("Content-Range", "")
        if resp.status_code != 206 or "/" not in rng:
            raise DownloadError(NETWORK, "no range support")
        return int(rng.rsplit("/", 1)[1])
    except ValueError:
        raise DownloadError(NETWORK, "bad content-range")
    finally:
        resp.close()


def fetch_entries(session=None, url: str = APK_URL) -> dict[str, bytes]:
    """The four files, verified, keyed by their file name here."""
    session = session or _default_session()
    try:
        final = resolve_url(session, url)
        size = _total_size(session, final)
        reader = RangeFile(session, final, size)
        with zipfile.ZipFile(io.BufferedReader(reader, buffer_size=BLOCK)) as z:
            found: dict[str, bytes] = {}
            for entry, (name, expected_size, digest) in ENTRIES.items():
                try:
                    info = z.getinfo(entry)
                except KeyError:
                    raise DownloadError(VERIFY, f"missing {entry}")
                if info.file_size != expected_size:
                    raise DownloadError(VERIFY, f"unexpected size for {entry}")
                data = z.read(info)
                if hashlib.sha256(data).hexdigest() != digest:
                    raise DownloadError(VERIFY, f"digest mismatch for {entry}")
                found[name] = data
            return found
    except DownloadError:
        raise
    except zipfile.BadZipFile as exc:
        raise DownloadError(VERIFY, f"bad archive: {exc}")
    except OSError as exc:
        raise DownloadError(NETWORK, str(exc))
    except Exception as exc:  # requests exceptions and anything the transport raises
        raise DownloadError(NETWORK, f"{type(exc).__name__}: {exc}")


def install(pack_dir: str, files: dict[str, bytes]) -> None:
    """Write the verified files into pack_dir/classic/ without touching any
    other file. Raises DownloadError(WRITE) when the folder is not writable."""
    target = os.path.join(pack_dir, CLASSIC_FOLDER)
    staged: list[tuple[str, str]] = []
    try:
        os.makedirs(target, exist_ok=True)
        for name, data in files.items():
            fd, tmp = tempfile.mkstemp(prefix=".dl-", suffix=".tmp", dir=target)
            staged.append((tmp, os.path.join(target, name)))
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
        for tmp, final in staged:
            os.replace(tmp, final)
        staged = []
    except OSError as exc:
        raise DownloadError(WRITE, str(exc))
    finally:
        for tmp, _final in staged:
            try:
                os.remove(tmp)
            except OSError:
                pass


def download_classic_sounds(pack_dir: str, session=None, url: str = APK_URL,
                            cancelled: Optional[Callable[[], bool]] = None) -> None:
    """Fetch, verify and install. Raises DownloadError; on any error nothing
    in pack_dir changes."""
    # Fail early, before any transfer, when the folder cannot be written.
    probe = os.path.join(pack_dir, CLASSIC_FOLDER)
    try:
        os.makedirs(probe, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".probe-", dir=probe)
        os.close(fd)
        os.remove(tmp)
    except OSError as exc:
        raise DownloadError(WRITE, str(exc))
    files = fetch_entries(session, url)
    if cancelled and cancelled():
        raise DownloadError(NETWORK, "cancelled")
    install(pack_dir, files)
    log.info("old WhatsApp sounds (2016) installed in %s", probe)
