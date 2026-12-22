"""Profile pictures of the WhatsApp-style layout.

Asked for the way the "Profile picture" button does (the local server, then
WhatsApp's CDN), for the rows on screen only, one at a time and never while
disconnected. An answer is one of three: a picture, "has none" and "could not
tell". Only the first two are remembered; the third is asked again later.

On disk a picture is encrypted with the account's key, under a name made with
that key, and goes away with the account's other data (clear_local_data()).
Pictures of locked chats stay in memory.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import logging
import os
import threading
import time

REFRESH_SECONDS = 3 * 24 * 3600
#: Decoded pictures kept in memory; the oldest goes first.
MAX_PICTURES = 400
#: Between two requests, after a failure of one picture, and after several
#: failures in a row, in seconds.
REQUEST_INTERVAL = 0.7
RETRY_AFTER = 15 * 60
PAUSE_AFTER_FAILURES = 5
#: Side of the stored square, in pixels.
STORED_SIDE = 160
_SUFFIXES = ("@s.whatsapp.net", "@c.us", "@lid", "@g.us")


def wanted(jid) -> bool:
    """Only people and groups have pictures here."""
    return isinstance(jid, str) and jid.endswith(_SUFFIXES) and not jid.startswith("status@")


def avatars_of(main_window) -> "AvatarStore | None":
    return getattr(main_window, "_wa_avatars", None)


def _call_after(function, *args):
    import wx
    try:
        wx.CallAfter(function, *args)
    except Exception:       # the application is closing
        pass


class AvatarStore:
    def __init__(self, main_window, folder=None, post=_call_after, clock=time.time, start=True):
        self.main_window = main_window
        self._folder_path = folder
        self._post = post
        self._clock = clock
        self._start_worker = start
        self._lock = threading.Lock()       # the memory: also taken while painting
        self._disk = threading.Lock()       # the files: never waited for by it
        self._wake = threading.Event()
        self._worker = None
        self._generation = 0        # clear() drops what is still on its way
        self._visible = {}          # owner -> [jid], last drawn first
        self._pictures = {}         # jid -> image bytes, b"" for "has none"
        self._stale = set()         # shown from disk, to be asked again
        self._retry_at = {}         # jid -> when a failed one may be asked again
        self._bitmaps = {}          # (jid, size) -> wx.Bitmap | None
        self._failures = 0
        self._listeners = []

    # ── Asked by the drawing, on the window's thread ─────────────────────────

    def add_listener(self, refresh):
        """*refresh(jid)* is called when a picture changed."""
        self._listeners.append(refresh)

    def key_of(self, jid) -> str:
        """One key for the forms of one contact."""
        if not wanted(jid):
            return ""
        jid = jid.replace("@c.us", "@s.whatsapp.net")
        if jid.endswith("@lid"):
            jid = (getattr(self.main_window, "_lid_to_phone", None) or {}).get(jid) or jid
        return jid

    def show(self, owner, jids):
        """*jids* are what *owner* has on screen now: only these are ever
        looked for."""
        keys = [self.key_of(jid) for jid in jids if wanted(jid)]
        with self._lock:
            self._visible.pop(owner, None)
            self._visible = {owner: keys, **self._visible}
        if self._next_job() is not None:
            self._run()

    def bitmap(self, jid, size):
        """The round picture at *size* pixels, or None (initials are drawn)."""
        key = self.key_of(jid)
        size = int(size)
        if not key:
            return None
        with self._lock:
            if (key, size) in self._bitmaps:
                return self._bitmaps[(key, size)]
            data = self._pictures.get(key)
            if data is None:
                return None
            bitmap = self._bitmaps[(key, size)] = round_bitmap(data, size) if data else None
            while len(self._bitmaps) > MAX_PICTURES:
                del self._bitmaps[next(iter(self._bitmaps))]
            return bitmap

    def _names_of(self, jid) -> set:
        """Every form of the JID: a picture may have been stored under the
        @lid, before its phone number was known."""
        from core.remote_message_state import chat_aliases
        return (chat_aliases(self.main_window, jid) | {jid}) - {""}

    def forget(self, jid):
        """The contact changed the picture: drop it in every form of the JID."""
        names = self._names_of(jid)
        keys = {self.key_of(name) for name in names} - {""}
        with self._lock:
            self._generation += 1       # an answer on its way may be the old one
            for key in keys:
                self._drop(key)
        with self._disk:            # after any read of the old file
            with self._lock:
                for key in keys:
                    self._drop(key)
            for name in names | keys:
                self._remove_file(name)
        for key in keys:        # a phone's lock comes on a thread of its own
            self._post(self._tell, key)

    def clear(self):
        """The account's data is being removed."""
        with self._lock:
            self._generation += 1
            self._pictures.clear()
            self._bitmaps.clear()
            self._stale.clear()
            self._retry_at.clear()
            self._visible.clear()
        with self._disk:
            pass                # what was being written is written: its folder goes next

    def _drop(self, key):
        self._pictures.pop(key, None)
        self._stale.discard(key)
        self._retry_at.pop(key, None)
        for entry in [entry for entry in self._bitmaps if entry[0] == key]:
            del self._bitmaps[entry]

    def _tell(self, key):
        for refresh in list(self._listeners):
            try:
                refresh(key)
            except RuntimeError:        # its window is gone
                self._listeners.remove(refresh)

    # ── Looking for them, on one thread of its own ───────────────────────────

    def _run(self):
        if self._worker is None and self._start_worker:
            self._worker = threading.Thread(target=self._work, name="wa-avatars", daemon=True)
            self._worker.start()
        self._wake.set()

    def _next_job(self):
        """The first picture on screen still to be found, or None."""
        now = self._clock()
        with self._lock:
            for keys in self._visible.values():
                for key in keys:
                    known = key in self._pictures and key not in self._stale
                    if not known and self._retry_at.get(key, 0) <= now:
                        return key
        return None

    def _online(self) -> bool:
        mw = self.main_window
        return (bool(getattr(mw, "_wa_connected", False)) and bool(getattr(mw, "token", None))
                and not getattr(mw, "offline_mode", False))

    def _work(self):
        while not getattr(self.main_window, "_shutting_down", False):
            job = self._next_job()
            if job is None:
                self._wake.wait(60)
                self._wake.clear()
                continue
            try:
                asked = self.step(job)
            except Exception as exc:
                logging.warning("[avatars] %s", type(exc).__name__)
                self._later(job)
                asked = True
            if self._failures >= PAUSE_AFTER_FAILURES:
                self._failures = 0
                time.sleep(60)
            elif asked:
                time.sleep(REQUEST_INTERVAL)

    # _lock may be taken while _disk is held, never the other way round.

    def step(self, key) -> bool:
        """Find one picture: on disk, else on the network. True when something
        was asked over the network. A locked chat's is never on disk, whichever
        list it is drawn in, and one left there from before is removed."""
        generation = self._generation
        private = self.main_window.is_chat_locked(key)
        if private:
            with self._disk:
                for name in self._names_of(key):
                    self._remove_file(name)
        if key not in self._pictures and not private:
            with self._disk:
                data, age = self._read(key)
                if data is not None:
                    self._found(key, data, generation, stale=age > REFRESH_SECONDS)
                    return False
        if not self._online():
            self._later(key, 20)
            return False
        state, data = self._ask(key)
        if state == "failed":
            self._failures += 1
            self._later(key)
            return True
        self._failures = 0
        data = square_picture(data) if state == "picture" else b""
        if state == "picture" and not data:
            self._later(key)        # not a picture we can read
            return True
        with self._disk:        # nothing is written after clear() or forget()
            if not private and generation == self._generation:
                self._write(key, data)
        self._found(key, data, generation)
        return True

    def _later(self, key, seconds=RETRY_AFTER):
        with self._lock:
            self._stale.discard(key)        # keep showing the old one meanwhile
            self._retry_at[key] = self._clock() + seconds

    def _found(self, key, data, generation, stale=False):
        with self._lock:
            if generation != self._generation:
                return
            self._drop(key)
            self._pictures[key] = data
            if stale:
                self._stale.add(key)
            while len(self._pictures) > MAX_PICTURES:
                self._pictures.pop(next(iter(self._pictures)))
        self._post(self._tell, key)

    def _ask(self, key):
        from core import profile_picture, tls_trust
        from core.api_client import api_get
        mw = self.main_window
        return profile_picture.fetch_profile_picture_state(
            f"{mw.wpp_server}:{mw.wpp_port}", mw.token, key, api_get, tls_trust.get,
            profile_picture.stored_picture_url(getattr(mw, "contacts", None), key), small=True)

    # ── Disk ─────────────────────────────────────────────────────────────────

    def _file(self, key):
        folder = self._folder_path
        if folder is None:
            from app_paths import data_path
            folder = data_path("avatars")
        secret = self.main_window.key
        secret = secret if isinstance(secret, bytes) else str(secret).encode()
        name = hmac.new(secret, key.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
        return os.path.join(folder, f"{name}.wzavatar")

    def _read(self, key):
        """(picture bytes, age in seconds); (None, 0) when there is no file."""
        from core.utils import decrypt_bytes
        try:
            path = self._file(key)
            with open(path, "rb") as handle:
                data = decrypt_bytes(handle.read(), self.main_window.key)
            return data, max(0, self._clock() - os.path.getmtime(path))
        except FileNotFoundError:
            return None, 0
        except Exception as exc:        # another key, a damaged file
            logging.info("[avatars] stored picture not read: %s", type(exc).__name__)
            return None, 0

    def _write(self, key, data):
        from core.utils import encrypt
        try:
            path = self._file(key)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            temporary = f"{path}.tmp"
            with open(temporary, "wb") as handle:
                handle.write(encrypt(data, self.main_window.key))
            os.replace(temporary, path)
        except Exception as exc:
            logging.warning("[avatars] picture not stored: %s", type(exc).__name__)

    def _remove_file(self, key):
        try:
            os.remove(self._file(key))
        except FileNotFoundError:
            pass
        except Exception as exc:
            logging.warning("[avatars] stored picture not removed: %s", type(exc).__name__)


def forget_stored_picture(main_window, jid):
    """A chat was just locked, here or on the phone: its picture leaves the
    disk, also when the layout that stored it is off now."""
    try:
        store = avatars_of(main_window) or AvatarStore(main_window, start=False)
        if os.path.isdir(os.path.dirname(store._file(jid))):
            store.forget(jid)
    except Exception as exc:
        logging.warning("[avatars] a locked chat's picture not removed: %s", type(exc).__name__)


# ── Pictures ─────────────────────────────────────────────────────────────────

def _image(data):
    import wx
    with wx.LogNull():
        return wx.Image(io.BytesIO(data))


def square_picture(data) -> bytes:
    """The middle square of a picture, small, as PNG; b"" if it is not one."""
    import wx
    image = _image(data)
    if not image.IsOk():
        return b""
    side = min(image.GetWidth(), image.GetHeight())
    image = image.GetSubImage(wx.Rect((image.GetWidth() - side) // 2,
                                      (image.GetHeight() - side) // 2, side, side))
    if side > STORED_SIDE:
        image = image.Scale(STORED_SIDE, STORED_SIDE, wx.IMAGE_QUALITY_HIGH)
    out = io.BytesIO()
    return out.getvalue() if image.SaveFile(out, wx.BITMAP_TYPE_PNG) else b""


_alphas = {}


def circle_alpha(size: int) -> bytes:
    """Alpha channel of a disc *size* pixels wide, with a soft edge."""
    if size not in _alphas:
        radius = size / 2.0
        out = bytearray(size * size)
        for y in range(size):
            dy = y + 0.5 - radius
            for x in range(size):
                dx = x + 0.5 - radius
                edge = radius - (dx * dx + dy * dy) ** 0.5
                out[y * size + x] = max(0, min(255, int(edge * 255)))
        _alphas[size] = bytes(out)
    return _alphas[size]


def round_bitmap(data, size):
    import wx
    image = _image(data)
    if not image.IsOk():
        return None
    image = image.Scale(size, size, wx.IMAGE_QUALITY_HIGH)
    if not image.HasAlpha():
        image.InitAlpha()
    image.SetAlpha(circle_alpha(size))
    return wx.Bitmap(image)
