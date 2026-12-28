"""The bridge's copy of the app state entries whatsmeow has no event for: labels
and custom lists (`label_edit`, `label_jid`), who sees my Status
(`status_privacy`), "Keep chats archived" (`setting_unarchiveChats`, read
by chat_archive.py) and the favourite stickers (`favoriteSticker`, read by
stickers.py).

WinZapp's neonize build emits `AppStateMutationEv` for every mutation, set or
remove, with its collection and version, also during a full sync
(neonize_patches/whatsmeow/0003). The entries of INDEXES are kept in
`app_state.db` in the session folder: the index (JSON) and the serialized
SyncActionValue. A full sync re-sends every entry of a collection, so when it
completes (`AppStateSyncCompleteEv`, handled in contact_events.py, which calls
`full_sync_completed`) the entries it did not re-send are gone and are dropped.

`seeded(collection)` says the copy is complete: true after the first full sync
of that collection seen by this bridge (`ensure_seeded` asks for one). Until
then a route must not decide from it (a list not seen yet is not "no list").
A name added to INDEXES later was skipped by the full syncs before it, and
WhatsApp sends old entries only in a full sync: pass that `name` too, and the
answer is about a full sync that already kept it.

Every mutation's kind is logged once per (collection, index name, version,
operation), never its JIDs: that is how a new index is found on a live account.

The pure functions are at the top (tested in test_app_state_mirror.py).
"""
import json
import logging
import os
import sqlite3
import threading
import time
from responses import connected

log = logging.getLogger("bridge")

FILE = "app_state.db"
INDEXES = ("label_edit", "label_jid", "status_privacy", "setting_unarchiveChats",
           "favoriteSticker")
SEED_TIMEOUT = 12.0     # the client reads lists with a 15 s budget

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries(
  idx TEXT PRIMARY KEY, name TEXT NOT NULL, collection TEXT NOT NULL,
  version INTEGER NOT NULL, value BLOB NOT NULL, at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS seeded(collection TEXT PRIMARY KEY, at INTEGER NOT NULL);
"""


def wanted(index) -> bool:
    """Is this mutation index one the bridge keeps?"""
    return bool(index) and index[0] in INDEXES


def index_key(index) -> str:
    """The stored key of an index: its JSON, as WhatsApp hashes it."""
    return json.dumps(list(index), ensure_ascii=False, separators=(",", ":"))


def seed_key(collection, name="") -> str:
    """What the `seeded` table calls a complete collection, or a complete
    index `name` of it."""
    return f"{collection}/{name}" if name else collection


def describe(collection, index, version, remove) -> tuple:
    """What is logged about a mutation: no JID, only its kind, and of each
    argument that is an address only its server ('contact[c.us]'), which is
    what tells the index forms apart."""
    name = str(index[0]) if index else ""
    servers = [str(arg).rpartition("@")[2] for arg in index[1:] if "@" in str(arg)]
    if servers:
        name += "[" + ",".join(servers) + "]"
    return (str(collection), name, int(version), bool(remove))


class Mirror:
    """The stored entries of one session. Thread-safe: neonize's thread writes,
    the routes read from executor threads."""

    def __init__(self, path):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.RLock()
        self._full_seen = {}         # collection -> keys re-sent by the running full sync
        self._copy_asked = set()     # collections whose copy the phone may still send
        self._seeded = {}            # seed_key -> threading.Event
        self._logged = set()
        with self._lock:
            self._conn.executescript(SCHEMA)
            for (key,) in self._conn.execute("SELECT collection FROM seeded"):
                self._event(key).set()

    def close(self):
        with self._lock:
            self._conn.close()

    def _event(self, key):
        with self._lock:
            return self._seeded.setdefault(key, threading.Event())

    # ------------------------------------------------------------- writes
    def apply(self, collection, index, version, remove, value_bytes, full_sync=False):
        """One mutation (value_bytes: the serialized SyncActionValue)."""
        kind = describe(collection, index, version, remove)
        if kind not in self._logged:
            self._logged.add(kind)
            log.info("app state: %s %s v%d %s", kind[0], kind[1] or "?", kind[2],
                     "remove" if kind[3] else "set")
        if not wanted(index):
            return
        key = index_key(index)
        with self._lock:
            if full_sync or collection in self._full_seen:
                # a change that arrives during a full sync is newer than it
                self._full_seen.setdefault(collection, set()).add(key)
            if remove:
                self._conn.execute("DELETE FROM entries WHERE idx=?", (key,))
            else:
                self._conn.execute(
                    "INSERT OR REPLACE INTO entries(idx, name, collection, version, value, at) "
                    "VALUES(?,?,?,?,?,?)",
                    (key, index[0], collection, int(version), bytes(value_bytes),
                     int(time.time())))
            self._conn.commit()

    def full_sync_failed(self, collection):
        """Forgets what a full sync that did not complete had re-sent. Called when
        whatsmeow says one failed, and before a download asked for here: one that
        lacked an app state key ends without saying anything.

        Not once the phone was asked for its copy: that copy arrives as a full
        sync of its own, at any time and beside the failing ones, and what it
        already re-sent would then be deleted when it completes. An entry kept
        by mistake goes with the next full sync; a deleted one does not return."""
        with self._lock:
            if collection not in self._copy_asked:
                self._full_seen.pop(collection, None)

    def copy_asked(self, collection):
        """The phone is about to be asked for its copy of `collection`."""
        with self._lock:
            self._copy_asked.add(collection)

    def full_sync_completed(self, collection):
        """A full sync of `collection` finished: drop what it did not re-send."""
        keys = [seed_key(collection), *(seed_key(collection, name) for name in INDEXES)]
        with self._lock:
            seen = self._full_seen.pop(collection, set())
            stale = [key for (key,) in self._conn.execute(
                "SELECT idx FROM entries WHERE collection=?", (collection,)) if key not in seen]
            self._conn.executemany("DELETE FROM entries WHERE idx=?", [(k,) for k in stale])
            self._conn.executemany("INSERT OR REPLACE INTO seeded(collection, at) VALUES(?,?)",
                                   [(key, int(time.time())) for key in keys])
            self._conn.commit()
        for key in keys:
            self._event(key).set()
        if stale:
            log.info("app state: %d %s entr(ies) gone after a full sync", len(stale), collection)

    # -------------------------------------------------------------- reads
    def seeded(self, collection, name="") -> bool:
        return self._event(seed_key(collection, name)).is_set()

    def wait_seeded(self, collection, timeout, name="") -> bool:
        return self._event(seed_key(collection, name)).wait(timeout)

    def entries(self, name):
        """[(index list, version, value bytes)] of the index `name`."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT idx, version, value FROM entries WHERE name=? ORDER BY idx",
                (name,)).fetchall()
        return [(json.loads(key), version, value) for key, version, value in rows]


def mirror_of(s) -> Mirror:
    """The session's mirror, created on first use."""
    mirror = getattr(s, "app_state", None)
    if mirror is None:
        os.makedirs(s.folder, exist_ok=True)
        mirror = s.app_state = Mirror(os.path.join(s.folder, FILE))
    return mirror


def supported() -> bool:
    """Does the installed neonize emit AppStateMutationEv (WinZapp's build)?"""
    try:
        import neonize.events as nev
    except ImportError:
        return False
    return hasattr(nev, "AppStateMutationEv")


def ensure_seeded(s, collection, timeout=SEED_TIMEOUT, name="") -> bool:
    """Makes the copy of `collection` complete (for the index `name`, when it was
    added to INDEXES after the first release that kept the collection): on the
    first call a full sync of it (the same download repair_collection does).
    Runs on a thread, and never longer than `timeout`: a collection out of sync
    waits for the phone's copy, up to 90 s and more, and goes on without the
    caller, who finds it ready the next time."""
    mirror = mirror_of(s)
    if mirror.seeded(collection, name):
        return True
    if not connected(s):
        return False
    until = time.monotonic() + timeout
    download = _download_of(s, collection)
    if not download.done.wait(timeout) or not download.ok:
        # its events may have arrived while it was still returning
        return mirror.seeded(collection, name)
    # the events of the download reach the mirror on neonize's thread
    return mirror.wait_seeded(collection, max(0.0, until - time.monotonic()), name)


class _Download:
    """A full sync of one collection, running on its own thread."""

    def __init__(self, s, collection):
        self.done, self.ok = threading.Event(), False
        self._s, self._collection = s, collection

    def run(self):
        try:
            mirror_of(self._s).full_sync_failed(self._collection)
            self.ok = bool(self._s.repair_collection(self._collection, force=True))
        except Exception:
            log.exception("app state: download of %s", self._collection)
        finally:
            with _downloads_guard:
                self._s.app_state_downloads.pop(self._collection, None)
            self.done.set()


_downloads_guard = threading.Lock()


def _download_of(s, collection) -> _Download:
    """The running download of `collection`, started when there is none: callers
    that come meanwhile share it."""
    with _downloads_guard:
        running = getattr(s, "app_state_downloads", None)
        if running is None:
            running = s.app_state_downloads = {}
        download = running.get(collection)
        if download is None:
            log.info("app state: downloading %s once to learn its lists and labels", collection)
            download = running[collection] = _Download(s, collection)
            threading.Thread(target=download.run, daemon=True, name="app-state-seed").start()
    return download


def learn(s, collection, name) -> None:
    """Starts, without waiting, the download that completes `name`, if needed."""
    if supported():
        ensure_seeded(s, collection, timeout=0, name=name)


def send(s, collection, mutations) -> None:
    """Sends one patch of `mutations` [(index, version, SyncActionValue,
    remove)] to `collection` and, once WhatsApp accepted it, keeps them in the
    mirror (whatsmeow's echo of the patch would arrive later, on neonize's
    thread). A collection out of sync (LTHash, 409) is downloaded again and
    the patch sent once more. Raises when it is refused. Runs on a thread."""
    from neonize.proto.Neonize_pb2 import MutationInfo, PatchInfo
    kind = PatchInfo.WAPatchName.Value(collection.upper())
    patch = PatchInfo(Timestamp=time.time_ns(), Type=kind)
    for index, version, value, remove in mutations:
        mutation = MutationInfo(Index=list(index), Version=version, Value=value)
        if remove:          # a field only WinZapp's build has (neonize_patches/)
            mutation.Remove = True
        patch.Mutations.append(mutation)
    try:
        s.client.send_app_state(patch)
    except Exception as error:
        if "LTHash" not in str(error) and "409" not in str(error):
            raise
        if not s.repair_collection(collection):
            raise
        s.client.send_app_state(patch)
    mirror = mirror_of(s)
    for index, version, value, remove in mutations:
        mirror.apply(collection, list(index), version, remove, value.SerializeToString())
        try:
            import label_events
            label_events.association(s, index, remove, False, value)
        except Exception:
            # The patch was accepted: an event failure must not invite a resend.
            log.exception("label association notification")


def register_events(cli, s):
    """Wires AppStateMutationEv of the neonize client `cli` to the session's
    mirror and sets `s.app_state_synced`, which contact_events calls when a
    full sync completes. An older neonize build has no such event: nothing is
    registered and the routes that need the mirror answer 501."""
    import neonize.events as nev

    if not hasattr(nev, "AppStateMutationEv"):
        return
    mirror = mirror_of(s)
    s.app_state_synced = mirror.full_sync_completed

    if hasattr(nev, "AppStateSyncErrorEv"):          # neonize 0.12
        @cli.event(nev.AppStateSyncErrorEv)
        def _sync_error(c, e):
            # whatsmeow could not sync a collection: the log says which, so a
            # report of stale labels, lists or settings can be traced to it
            log.warning("app state sync error in collection %s (full sync: %s)",
                        e.Name, bool(e.FullSync))
            # Whoever asked for it (a repair, whatsmeow itself): what it had
            # re-sent must not protect an entry removed before the next one.
            if e.FullSync:
                mirror.full_sync_failed(e.Name)

    @cli.event(nev.AppStateMutationEv)
    def _mutation(c, e):
        try:
            value = e.Action.SerializeToString() if e.HasField("Action") else b""
            mirror.apply(e.Name, list(e.Index), e.Version, e.Remove, value, e.FromFullSync)
            if (not e.FromFullSync and e.Name == "regular_low"
                    and list(e.Index) == ["setting_unarchiveChats"] and (e.Remove or (
                        e.HasField("Action") and e.Action.HasField("unarchiveChatsSetting")
                        and e.Action.unarchiveChatsSetting.HasField("unarchiveChats")))):
                import chat_archive
                keep = chat_archive.keep_archived(mirror.entries(chat_archive.SETTING))
                s.emit("privacy-settings-changed", {"session": s.name, "keepArchived": keep})
            if (not e.FromFullSync and e.Name == "regular_high"
                    and list(e.Index) == ["status_privacy"]):
                import status_privacy
                if e.Remove:
                    status = status_privacy.status_field(None, ())
                elif (e.HasField("Action") and e.Action.HasField("statusPrivacy")
                      and e.Action.statusPrivacy.HasField("mode")):
                    action = e.Action.statusPrivacy
                    valid = len(action.userJID) <= status_privacy.MAX_LIST and all(
                        status_privacy.PERSON.fullmatch(status_privacy.client_jid(p))
                        for p in action.userJID)
                    status = status_privacy.status_field(action.mode, action.userJID) if valid else None
                else:
                    status = None
                if status is not None:
                    s.emit("privacy-settings-changed", {"session": s.name, "status": status})
            import label_events
            label_events.association(s, e.Index, e.Remove, e.FromFullSync,
                                     e.Action if e.HasField("Action") else None)
        except Exception:
            log.exception("app state mutation")
        # neonize keeps one handler per event: the mutations no other event
        # carries are dispatched from here
        try:
            import phone_chat_clear
            phone_chat_clear.handle(s, list(e.Index), e.Remove, e.FromFullSync,
                                    e.Action if e.HasField("Action") else None)
        except Exception:
            log.exception("chat clear on the phone")
