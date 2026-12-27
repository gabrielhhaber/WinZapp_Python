"""Profile pictures of the WhatsApp-style layout (client/ui/wa_views/avatars.py)
and the three answers of core/profile_picture.py. No request leaves the test."""
import os
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from core import profile_picture
from ui.wa_views import avatars

ANA, ANA_LID = "5511900000001@s.whatsapp.net", "777@lid"
JPEG = b"\xff\xd8\xff" + b"x" * 20


class _Answer:
    def __init__(self, status=200, payload=None, content=b""):
        self.status_code, self._payload, self.content = status, payload, content

    def json(self):
        return self._payload


@pytest.mark.parametrize("server,cdn,expected", [
    (_Answer(payload={"status": "success", "response": {"img": "https://a/s", "imgFull": "https://a/f"}}),
     _Answer(content=JPEG), ("picture", JPEG)),
    (_Answer(payload={"status": "success", "response": None}), None, ("none", b"")),
    (_Answer(payload={"status": "error", "response": None}), None, ("failed", b"")),
    (_Answer(status=500), None, ("failed", b"")),
    (_Answer(payload={"status": "success", "response": {"id": "1", "eurl": None}}), None, ("none", b"")),
    (_Answer(payload={"status": "error", "response": {}}), None, ("failed", b"")),
    (_Answer(payload={"response": "https://a/x"}), _Answer(status=403), ("failed", b"")),
    (_Answer(payload={"response": "https://a/x"}), _Answer(content=b"<html>"), ("failed", b"")),
])
def test_the_three_answers(server, cdn, expected):
    args = ("http://x", "t", ANA, lambda *a, **k: server, lambda *a, **k: cdn)
    assert profile_picture.fetch_profile_picture_state(*args) == expected
    assert profile_picture.fetch_profile_picture(*args) == (expected[1] or None)


def test_the_small_picture_is_asked_for_first():
    urls = []
    payload = {"response": {"eurl": "https://a/e", "img": "https://a/small", "imgFull": "https://a/full"}}
    for small in (True, False):
        profile_picture.fetch_profile_picture_state(
            "http://x", "t", ANA, lambda *a, **k: _Answer(payload=payload),
            lambda url, **k: urls.append(url) or _Answer(content=JPEG), small=small)
    assert urls == ["https://a/small", "https://a/full"]


# ── The store ────────────────────────────────────────────────────────────────

@pytest.fixture
def window():
    window_locked = set()
    return SimpleNamespace(key=Fernet.generate_key(), token="t", _wa_connected=True, contacts={},
                           _lid_to_phone={ANA_LID: ANA}, _phone_to_lid={ANA: ANA_LID},
                           wpp_server="http://x", wpp_port=1, locked=window_locked,
                           is_chat_locked=lambda jid: jid in window_locked)


@pytest.fixture
def store(window, tmp_path, monkeypatch):
    clock = [1_700_000_000.0]
    # What the store keeps is the picture as it came: decoding is tested below.
    monkeypatch.setattr(avatars, "square_picture", lambda data: data)
    made = avatars.AvatarStore(window, folder=str(tmp_path / "avatars"), start=False,
                               post=lambda function, *args: function(*args), clock=lambda: clock[0])
    made.now = clock
    made.asked = []
    made.answers = {}
    monkeypatch.setattr(made, "_ask", lambda key: made.asked.append(key) or made.answers.get(key, ("none", b"")))
    return made


def run(store):
    """What the thread does until nothing is left to look for."""
    for _ in range(50):
        job = store._next_job()
        if job is None:
            return
        store.step(job)
    raise AssertionError("it never stops asking")


def files(store):
    return sorted(os.listdir(store._folder_path)) if os.path.isdir(store._folder_path) else []


def test_who_has_a_picture():
    assert avatars.wanted(ANA) and avatars.wanted("1@g.us") and avatars.wanted(ANA_LID)
    assert not any(avatars.wanted(jid) for jid in ("status@broadcast", "1@newsletter", "", None))


def test_only_the_rows_on_screen_are_asked_for(store):
    store.show("list", [ANA, "b@s.whatsapp.net"])
    store.show("list", ["c@s.whatsapp.net"])       # scrolled on before any was asked
    run(store)
    assert store.asked == ["c@s.whatsapp.net"]


def test_the_forms_of_one_contact_are_asked_once(store):
    store.show("list", [ANA_LID, ANA, ANA.replace("@s.whatsapp.net", "@c.us")])
    run(store)
    assert store.asked == [ANA]


def test_a_picture_is_encrypted_and_its_name_tells_nothing(store, window):
    store.answers[ANA] = ("picture", JPEG)
    store.show("list", [ANA])
    run(store)
    name, = files(store)
    with open(os.path.join(store._folder_path, name), "rb") as handle:
        stored = handle.read()
    assert JPEG not in stored and Fernet(window.key).decrypt(stored) == JPEG
    import hashlib
    assert hashlib.sha256(ANA.encode()).hexdigest()[:16] not in name and "5511" not in name


def _again(store, monkeypatch):
    """The store of the next start."""
    other = avatars.AvatarStore(store.main_window, folder=store._folder_path, start=False,
                                post=lambda function, *args: function(*args), clock=lambda: store.now[0])
    other.asked = []
    monkeypatch.setattr(other, "_ask", lambda key: other.asked.append(key) or ("failed", b""))
    return other


@pytest.mark.parametrize("answer", [("picture", JPEG), ("none", b"")])
def test_an_answer_lasts_for_days_and_then_is_asked_again(store, monkeypatch, answer):
    store.answers[ANA] = answer
    store.show("list", [ANA])
    run(store)
    path = os.path.join(store._folder_path, files(store)[0])
    os.utime(path, (store.now[0], store.now[0]))
    soon = _again(store, monkeypatch)
    soon.show("list", [ANA])
    run(soon)
    assert soon.asked == [] and soon._pictures[ANA] == answer[1]
    store.now[0] += avatars.REFRESH_SECONDS + 10
    later = _again(store, monkeypatch)
    later.show("list", [ANA])
    run(later)
    assert later.asked == [ANA] and later._pictures[ANA] == answer[1]      # the failure keeps the old one


def test_a_failure_is_not_an_answer(store):
    store.answers[ANA] = ("failed", b"")
    store.show("list", [ANA])
    run(store)
    assert store.asked == [ANA] and files(store) == [] and ANA not in store._pictures
    store.now[0] += avatars.RETRY_AFTER + 1
    store.answers[ANA] = ("picture", JPEG)
    run(store)
    assert store._pictures[ANA] == JPEG


def test_nothing_is_asked_while_disconnected(store, window):
    window._wa_connected = False
    store.show("list", [ANA])
    run(store)
    assert store.asked == []
    window._wa_connected = True
    store.now[0] += 30
    run(store)
    assert store.asked == [ANA]


def test_a_locked_chat_leaves_nothing_on_disk(store, window):
    """Whichever list draws it: the status list knows nothing of locks."""
    window.locked.add(ANA)
    store.answers[ANA] = ("picture", JPEG)
    store._write(ANA, JPEG)                 # stored before the chat was locked
    store.show("status", [ANA])
    run(store)
    assert store._pictures[ANA] == JPEG and files(store) == [] and store.asked == [ANA]


@pytest.mark.parametrize("layout_on", [True, False])
def test_locking_a_chat_removes_its_stored_picture(store, window, monkeypatch, layout_on):
    store._write(ANA, JPEG)
    if layout_on:
        window._wa_avatars = store
    else:       # stored by an earlier run
        import app_paths
        monkeypatch.setattr(app_paths, "data_path", lambda name: store._folder_path)
    avatars.forget_stored_picture(window, ANA_LID)
    assert files(store) == []


@pytest.mark.parametrize("drawn", [True, False])
def test_a_picture_stored_before_the_number_was_known_goes_too(store, window, drawn):
    numbers, window._lid_to_phone = window._lid_to_phone, {}
    store._write(store.key_of(ANA_LID), JPEG)       # under the @lid
    window._lid_to_phone = numbers
    assert len(files(store)) == 1
    if drawn:
        window.locked.add(ANA)
        store.step(ANA)
    else:
        store.forget(ANA)
    assert files(store) == []


def test_forgetting_never_stops_the_lock():
    avatars.forget_stored_picture(SimpleNamespace(), ANA)


def test_both_locks_forget_the_picture(monkeypatch):
    from main_window import chat_lock, phone_chat_lock
    forgotten = []
    monkeypatch.setattr(chat_lock, "forget_stored_picture", lambda mw, jid: forgotten.append(jid))
    monkeypatch.setattr(phone_chat_lock, "forget_stored_picture", lambda mw, jid: forgotten.append(jid))
    monkeypatch.setattr(phone_chat_lock, "invalidate_storage_visibility", lambda *a, **k: None)
    phone = SimpleNamespace(_phone_lock_counterpart=lambda jid: "", _phone_lock_fp=lambda jid: jid,
                            _phone_locked_chats=set())
    sync = phone_chat_lock.PhoneChatLockMixin._sync_phone_chat_lock
    sync(phone, {"isLocked": True}, ANA, {})
    sync(phone, {"isLocked": True}, ANA, {})        # nothing new
    sync(phone, {"isLocked": False}, ANA, {})
    assert forgotten == [ANA]
    monkeypatch.setattr(chat_lock, "invalidate_storage_visibility", lambda *a, **k: None)
    nothing = lambda *args, **kwargs: None
    app = SimpleNamespace(
        _chat_lock_vault=SimpleNamespace(configured=True, lock_chat=nothing), _chat_lock_state_error=None,
        _chat_lock_unlocked=True, _chat_lock_canonical_jid=lambda jid: jid, _persist_chat_lock_vault=nothing,
        _cancel_chat_lock_timeout=nothing, _refresh_chat_lock_navigation=nothing, _schedule_set_chats=nothing,
        output=nothing, i18n=SimpleNamespace(t=lambda key: key))
    chat_lock.ChatLockMixin.lock_chat(app, "2@g.us")
    assert forgotten == [ANA, "2@g.us"]


def test_a_changed_picture_is_asked_again_in_every_form(store):
    told = []
    store.add_listener(told.append)
    store.answers[ANA] = ("picture", JPEG)
    store.show("list", [ANA])
    run(store)
    store.forget(ANA_LID)
    assert ANA not in store._pictures and files(store) == [] and ANA in told
    run(store)
    assert store.asked == [ANA, ANA]


def test_an_answer_that_arrives_after_the_data_was_removed_is_dropped(store, monkeypatch):
    def late(key):
        store.clear()
        return "picture", JPEG
    monkeypatch.setattr(store, "_ask", late)
    store.step(ANA)
    assert store._pictures == {} and files(store) == []


def test_painting_never_waits_for_the_disk(store, monkeypatch):
    """An antivirus can hold a file for a while; the window goes on."""
    store._pictures["b@s.whatsapp.net"] = b""
    store.answers[ANA] = ("picture", JPEG)
    free = []

    def write(key, data):
        free.append(store._lock.acquire(blocking=False))
        store._lock.release()
    monkeypatch.setattr(store, "_write", write)
    store.step(ANA)
    monkeypatch.setattr(store, "_remove_file", lambda key: write(key, None))
    store.forget(ANA)
    assert free and all(free)


def test_an_old_picture_read_while_it_is_forgotten_does_not_come_back(store, monkeypatch):
    """The two locks are taken in one order only: files, then memory."""
    store._write(ANA, JPEG)
    original = store._read

    def read(key):
        assert store._disk.locked()
        return original(key)
    monkeypatch.setattr(store, "_read", read)
    store.step(ANA)
    assert store._pictures[ANA] == JPEG
    removed = []
    monkeypatch.setattr(store, "_remove_file", lambda key: removed.append(store._disk.locked()))
    store.forget(ANA)
    assert ANA not in store._pictures and removed and all(removed)


def test_a_picture_forgotten_on_another_thread_is_drawn_again_by_the_window(store):
    posted, told = [], []
    store._post = lambda function, *args: posted.append((function, args))
    store.add_listener(told.append)
    store.forget(ANA)
    assert told == [] and posted
    for function, args in posted:
        function(*args)
    assert ANA in told


def test_a_file_of_another_key_is_ignored(store, window):
    store._write(ANA, JPEG)
    path = store._file(ANA)
    with open(path, "wb") as handle:
        handle.write(b"damaged")
    assert store._read(ANA) == (None, 0)


def test_a_listener_whose_window_is_gone_is_dropped(store):
    def gone(_key):
        raise RuntimeError("deleted")
    store.add_listener(gone)
    store._tell(ANA)
    assert store._listeners == []


def test_the_real_store_goes_with_the_other_account_data(monkeypatch):
    """clear_local_data() empties the folder; the store must let go first."""
    from core.remote_profile_picture import apply_picture_changed
    seen = []
    window = SimpleNamespace(contacts={}, chats={}, db=None, _wa_avatars=SimpleNamespace(forget=seen.append))
    apply_picture_changed(window, ANA)
    assert seen == [ANA]


def test_square_and_round_pictures(wx_app):
    import io
    import wx
    image = wx.Image(400, 200)
    image.SetRGB(wx.Rect(100, 0, 200, 200), 255, 0, 0)
    out = io.BytesIO()
    image.SaveFile(out, wx.BITMAP_TYPE_PNG)
    small = wx.Image(io.BytesIO(avatars.square_picture(out.getvalue())))
    assert small.GetSize() == (avatars.STORED_SIDE, avatars.STORED_SIDE)
    assert small.GetRed(1, 1) > 200                     # the middle of the picture
    assert avatars.square_picture(b"not a picture") == b""
    bitmap = avatars.round_bitmap(out.getvalue(), 10)
    assert bitmap.GetSize() == (10, 10)
    alpha = avatars.circle_alpha(10)
    assert len(alpha) == 100 and alpha[0] == 0 and alpha[55] == 255
