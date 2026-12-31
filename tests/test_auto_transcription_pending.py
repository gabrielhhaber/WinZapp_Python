"""The queue's "resume on next start" list and "open conversation first"."""

import pathlib
import types

import polib
import pytest

from core.transcription import auto_queue, gpu_gate, pending_store, queue_batch


class _Db:
    def __init__(self, stored=None):
        self.stored = stored
        self.rows, self.written = {}, []

    def get_message_by_id(self, jid, msg_id):
        return self.rows.get((jid, msg_id))

    def set_message_transcription(self, jids, msg_id, value):
        self.written.append((jids, msg_id, value))
        return True

    def get_metadata_json(self, key, default=None):
        return default if self.stored is None else self.stored

    def set_metadata_json(self, key, value):
        self.stored = value


def _queue(run, **options):
    return auto_queue.AutoTranscriptionQueue(run, start_worker=False, **options)


def test_the_open_conversation_goes_first_and_the_rest_keeps_its_order():
    ran = []
    opened = {"chat": "b"}
    queue = _queue(ran.append, priority=lambda item: item[0] == opened["chat"])
    for item in (("a", 1), ("b", 2), ("a", 3), ("b", 4)):
        queue.submit(item, item)
    queue.drain()
    assert ran == [("b", 2), ("b", 4), ("a", 1), ("a", 3)]


def test_without_priority_the_order_of_arrival_holds():
    ran = []
    queue = _queue(ran.append)
    for number in range(3):
        queue.submit(number, number)
    queue.drain()
    assert ran == [0, 1, 2]


def test_a_message_that_never_fits_is_given_up_and_may_be_submitted_again():
    now, ran = [0.0], []

    def run(item):
        ran.append(item)
        return auto_queue.RETRY if item == "big" else None

    queue = _queue(run, clock=lambda: now[0])
    queue.submit("big", "big")
    queue.submit("small", "small")
    for _ in range(5):
        queue.drain()
        now[0] += auto_queue.LATER_SECONDS
    assert ran == ["big", "small", "big", "big"]
    assert queue.submit("big", "big") == auto_queue.ACCEPTED


def test_a_pause_keeps_what_waits_and_what_arrives():
    now, ran = [0.0], []
    queue = _queue(ran.append, clock=lambda: now[0], waits_in_pause=True)
    queue.submit(1, 1)
    queue.pause(60)
    assert queue.submit(2, 2) == auto_queue.ACCEPTED
    queue.wake()  # a reconnection does not end it
    queue.drain()
    assert ran == [] and queue.pending == 2
    now[0] = 61
    queue.drain()
    assert ran == [1, 2]


def test_the_lifted_bound_lasts_until_the_queue_is_empty():
    queue = _queue(lambda item: None, max_pending=1, lifted_limit=3)
    queue.lift_limit()
    assert [queue.submit(n, n) for n in range(4)] == [auto_queue.ACCEPTED] * 3 + [auto_queue.FULL]
    queue.drain()
    assert [queue.submit(n, n) for n in (5, 6)] == [auto_queue.ACCEPTED, auto_queue.FULL]


@pytest.mark.parametrize("forget", ["drop_backlog", "clear"])
def test_one_dropped_while_it_runs_does_not_come_back(forget):
    queue = _queue(lambda item: getattr(queue, forget)() and None or auto_queue.LATER)
    queue.submit_backlog([("a", "a")])
    queue.drain()
    assert queue.pending == 0 and queue.owed() == []


def test_the_options_are_off_unless_ticked():
    name = auto_queue.SETTING_RESUME_PENDING
    assert auto_queue.option_on({}, name) is False
    assert auto_queue.option_on({"transcription": {name: "yes"}}, name) is False
    assert auto_queue.option_on({"transcription": {name: True}}, name) is True


def test_an_addition_waits_for_a_list_that_cannot_be_read_yet():
    db = _Db([["a", "old", 1.0]])
    answers = [OSError("busy"), OSError("busy")]
    read = db.get_metadata_json

    def busy(key, default=None):
        if answers:
            raise answers.pop()
        return read(key, default)

    db.get_metadata_json = busy
    store = pending_store.PendingStore(db, sleep=lambda seconds: None)
    store.add("a", "new")
    assert store.flush(5)
    assert [row[1] for row in db.stored] == ["old", "new"]


def test_removals_are_written_together():
    db = _Db([["a", str(number), 1.0] for number in range(100)])
    store = pending_store.PendingStore(db)
    writes = []
    db.set_metadata_json = lambda key, value: writes.append(len(value))
    for number in range(50):
        store.remove("a", str(number))
    assert store.flush(5)
    assert writes == [50]


def _loaded(store):
    found = []
    store.load(found.extend)
    assert store.flush(5)
    return found


def test_the_list_survives_a_new_store():
    db = _Db()
    store = pending_store.PendingStore(db)
    store.add("a", "1")
    store.add("a", "2")
    store.remove("a", "1")
    assert store.flush(5)
    assert _loaded(pending_store.PendingStore(db)) == [("a", "2")]


def test_old_entries_are_kept_and_broken_ones_dropped():
    db = _Db([["a", "old", 1.0], ["broken"], None])
    assert _loaded(pending_store.PendingStore(db)) == [("a", "old")]


def test_a_long_backlog_is_kept_whole_and_the_guard_holds(monkeypatch):
    db = _Db()
    store = pending_store.PendingStore(db)
    for number in range(1000):
        store.add("a", str(number))
    assert store.flush(5)
    assert len(db.stored) == 1000
    monkeypatch.setattr(pending_store, "MAX_ENTRIES", 5)
    store.add("a", "last")
    assert store.flush(5)
    assert len(db.stored) == 5


def test_the_list_can_be_cleared():
    db = _Db()
    store = pending_store.PendingStore(db)
    store.add("a", "1")
    store.clear()
    assert store.flush(5)
    assert db.stored == []


def _audio(msg_id, **extra):
    return {"key": {"id": msg_id}, "messageType": "audioMessage", "messageTimestamp": 1,
            "message": {"audioMessage": {"seconds": 5}}, **extra}


CHAT, LID = "5511999999999@s.whatsapp.net", "77@lid"


class _Now:
    """The transcription write queue, run at once."""

    def submit(self, work):
        work()


def _window(rows=(), owed=(), **options):
    """The glue over the real queue (no worker thread) and a database of
    `rows` {(jid, message id): message}; `run` is what each run answers."""
    from main_window.auto_transcription import AutoTranscriptionMixin

    class _Window(AutoTranscriptionMixin):
        conversations_panel = None
        _wa_connected = True
        _gpu_busy_said = False
        _lid_to_phone = {LID: CHAT}
        _media_failed_ids = {}

        def __init__(self):
            self.settings = {"transcription": {
                auto_queue.SETTING_AUTO_TRANSCRIBE: True, **options}}
            self.db = _Db([[*key, 9e12] for key in owed])
            self.rows = self.db.rows = dict(rows)
            self.cleaned = set()
            self.locked, self.ran, self.said, self.answers = set(), [], [], []
            self._transcription_write_queue = _Now()
            self.now = 0.0
            self._auto_transcription_queue = auto_queue.AutoTranscriptionQueue(
                self._run_auto_transcription, start_worker=False, clock=lambda: self.now,
                priority=self._auto_transcription_first,
                on_idle=self._auto_queue_idle, waits_in_pause=True,
                lifted_limit=pending_store.MAX_ENTRIES)
            self.queue = self._auto_transcription_queue

        def is_chat_locked(self, jid):
            return jid in self.locked

        def is_media_cleaned(self, msg_id):
            return msg_id in self.cleaned

        def _chat_jids_equivalent(self, left, right):
            return self._auto_chat_jid(left) == self._auto_chat_jid(right)

        def is_chat_hidden_by_vault(self, jid):
            return False

        def _transcription_copies(self, jid, msg_id):
            return []

        def _transcription_storage_jids(self, jid):
            return [jid, LID] if jid == CHAT else [jid]

        @staticmethod
        def _normalize_jid(jid):
            return jid

        def output(self, text, interrupt=False):
            self.said.append(text)

        class i18n:
            language = "en-US"
            t = staticmethod(lambda key: key + " {count}" if "batch" in key else key)

        def _auto_run(self, msg, *_hooks):
            self.ran.append(msg["key"]["id"])
            return self.answers.pop(0) if self.answers else (None, None)

        def saved(self):
            assert self._pending_transcriptions_get().flush(5)
            return [row[1] for row in self.db.stored or []]

    return _Window()


@pytest.fixture(autouse=True)
def _inline_call_after(monkeypatch):
    from main_window import auto_transcription

    monkeypatch.setattr(auto_transcription.wx, "CallAfter", lambda f, *a: f(*a))
    monkeypatch.setattr(auto_transcription, "data_path", lambda *parts: "/".join(parts))


KEEP = {auto_queue.SETTING_RESUME_PENDING: True}


def test_resuming_queues_old_audio_and_drops_what_is_gone():
    window = _window({(CHAT, "1"): _audio("1")}, owed=[(CHAT, "1"), (CHAT, "2")], **KEEP)
    window._auto_queue_connected()
    assert window.saved() == ["1", "2"]
    assert window.queue.backlog_waiting() == 2
    window.queue.drain()
    assert window.ran == ["1"] and window.saved() == []


def test_the_list_is_read_once_per_session_and_not_before_the_database_is_open():
    window = _window({(CHAT, "1"): _audio("1")}, owed=[(CHAT, "1")], **KEEP)
    db, window.db = window.db, None
    window._auto_queue_connected()  # connected first
    window.db = db
    window._auto_queue_connected()  # the database opened
    window.saved()
    assert window.queue.pending == 1
    window.queue.clear()
    window._auto_queue_connected()  # a reconnection
    window.saved()
    assert window.queue.pending == 0


def test_a_message_not_found_during_a_resync_is_not_gone():
    window = _window(owed=[(CHAT, "1")], **KEEP)
    window._initial_sync_running = True
    window._auto_queue_connected()
    window.saved()
    window.queue.drain()
    assert window.queue.pending == 1 and window.saved() == ["1"]
    window._initial_sync_running, window.rows[(CHAT, "1")] = False, _audio("1")
    window.now += auto_queue.LATER_SECONDS
    window.queue.drain()
    assert window.ran == ["1"]


def test_resuming_does_nothing_with_the_option_off():
    window = _window(owed=[(CHAT, "1")])
    window._auto_queue_connected()
    assert window.queue.pending == 0
    assert not hasattr(window, "_pending_transcriptions")


def test_the_previous_accounts_list_never_reaches_the_next_one():
    window = _window({(CHAT, "1"): _audio("1")}, owed=[(CHAT, "1")], **KEEP)
    window._auto_queue_connected()
    window.saved()
    window._forget_auto_transcriptions()
    window._submit_auto_transcription("new@s.whatsapp.net", _audio("9"))
    assert window.saved() == ["9"]
    window.queue.drain()
    assert window.ran == ["9"]


def test_a_message_is_judged_again_at_its_turn():
    from core.transcription import stored

    withdrawn = dict(_audio("w"), messageType="protocolMessage")
    decided = _audio("d", **{stored.TRANSCRIPTION_KEY: stored.tombstone(5.0)})
    window = _window({(CHAT, "w"): withdrawn, (CHAT, "d"): decided,
                      ("locked@g.us", "l"): _audio("l"), (CHAT, "ok"): _audio("ok")}, **KEEP)
    window.queue_untranscribed([(CHAT, "w"), (CHAT, "d"), ("locked@g.us", "l"), (CHAT, "ok")])
    window.locked.add("locked@g.us")
    window.queue.drain()
    assert window.ran == ["ok"] and window.saved() == []


def test_a_message_under_its_lid_has_one_key_and_is_found_there():
    window = _window({(LID, "1"): _audio("1")}, **KEEP)
    window._submit_auto_transcription(LID, _audio("1"))
    assert window._submit_auto_transcription(CHAT, _audio("1")) == auto_queue.DUPLICATE
    assert window.db.stored is None or window.saved() == ["1"]
    window.queue.clear()
    window.queue_untranscribed([(CHAT, "1")])
    window.queue.drain()
    assert window.ran == ["1"]


def test_only_the_first_arrivals_carry_their_message(monkeypatch):
    monkeypatch.setattr(auto_queue, "MAX_PENDING", 2)
    window = _window(**KEEP)
    for number in range(4):
        window._submit_auto_transcription(CHAT, _audio(str(number)))
    assert [item[2] is None for _key, item in window.queue._waiting] == [
        False, False, True, True]


def test_the_bound_holds_unless_the_user_asked_to_keep_the_queue(monkeypatch):
    monkeypatch.setattr(auto_queue, "MAX_PENDING", 2)
    for options, accepted in (({}, 2), (KEEP, 5)):
        window = _window(**options)
        for number in range(5):
            window._submit_auto_transcription(CHAT, _audio(str(number)))
        assert window.queue.pending == accepted


# -- What the queue is told about a run that failed ---------------------------

def test_the_open_conversation_goes_first_only_when_chosen():
    other = "5511888888888@s.whatsapp.net"
    rows = {(CHAT, "a"): _audio("a"), (other, "b"): _audio("b")}
    for options, order in (({}, ["b", "a"]),
                           ({auto_queue.SETTING_OPEN_CHAT_FIRST: True}, ["a", "b"])):
        window = _window(rows, **options)
        # Open under its @lid, queued under its phone.
        window.conversations_panel = types.SimpleNamespace(conversation={"remoteJid": LID})
        window._submit_auto_transcription(other, _audio("b"))
        window._submit_auto_transcription(CHAT, _audio("a"))
        window.queue.drain()
        assert window.ran == order


def _failed(window, code, resolution=None, **marks):
    from core.transcription import errors

    error = errors.TranscriptionError(code, "x")
    vars(error).update(marks)
    return window._auto_run_failed(error, resolution)


def test_only_the_gate_says_the_card_is_busy_and_only_once():
    from core.transcription import errors, preferences

    window = _window()
    nothing_fits = type("R", (), {"model_id": None,
                                  "model_none_reason": preferences.MODEL_NONE_NOTHING_FITS})()
    assert _failed(window, errors.INSUFFICIENT_VRAM) == auto_queue.RETRY
    assert _failed(window, errors.INSUFFICIENT_RAM) == auto_queue.RETRY
    assert _failed(window, errors.MODEL_NOT_INSTALLED, nothing_fits) == auto_queue.RETRY
    assert window.said == []
    for _ in range(2):
        assert _failed(window, errors.INSUFFICIENT_VRAM, card_busy=True) == auto_queue.LATER
    assert window.said == ["transcription_auto_gpu_waiting"]


def test_a_failure_offline_waits_for_the_connection():
    from core.transcription import errors

    window = _window({(CHAT, "1"): _audio("1")})
    window._wa_connected = False
    assert _failed(window, errors.FFMPEG_FAILED) == auto_queue.LATER
    window._submit_auto_transcription(CHAT, _audio("1"))
    window.queue.drain()
    assert window.ran == []
    window._wa_connected = True
    window._auto_queue_connected()
    window.queue.drain()
    assert window.ran == ["1"]
    assert _failed(window, errors.FFMPEG_FAILED) is None


@pytest.mark.parametrize("connected_again", ["before", "during"])
def test_a_reconnection_while_a_run_is_judged_is_not_missed(connected_again):
    from core.transcription import errors

    window = _window({(CHAT, "1"): _audio("1")})
    window._wa_connected = connected_again == "before"
    defer = window.queue.defer

    def back(seconds):
        defer(seconds)
        window._wa_connected = True

    window.queue.defer = back
    error = errors.TranscriptionError(errors.FFMPEG_FAILED, "x")
    assert window._auto_run_failed(error, None, offline=True) == auto_queue.LATER
    window._submit_auto_transcription(CHAT, _audio("1"))
    window.queue.drain()
    assert window.ran == ["1"]


def test_an_arrival_not_written_yet_is_not_taken_for_gone(monkeypatch):
    monkeypatch.setattr(auto_queue, "MAX_PENDING", 1)
    window = _window({(CHAT, str(n)): _audio(str(n)) for n in range(3)}, **KEEP)
    window.queue_untranscribed([(CHAT, str(n)) for n in range(3)])
    window._submit_auto_transcription(CHAT, _audio("new"))  # ahead of the old: carried
    window._submit_auto_transcription(CHAT, _audio("late"))  # one arrival ahead: not
    window.queue.drain()
    assert window.ran == ["new"]  # "late" not found: put off
    window.rows[(CHAT, "late")] = _audio("late")
    window.now += auto_queue.LATER_SECONDS
    window.queue.drain()
    assert "late" in window.ran and len(window.ran) == 5
    assert window.saved() == []


def test_only_what_has_just_arrived_waits_for_the_automatic_download():
    from main_window import auto_transcription

    window, waits = _window({(CHAT, "old"): _audio("old")}), []
    window._auto_fetch_media = lambda msg, path, wait: waits.append(wait)
    window._auto_run = lambda msg, voice, media, fetch: (fetch(msg, "p"), None)
    window._submit_auto_transcription(CHAT, _audio("new"))
    window.queue_untranscribed([(CHAT, "old")])
    window.queue.drain()
    assert 0 < waits[0] <= auto_transcription._DOWNLOAD_WAIT_SECONDS and waits[1] == 0


def test_a_converted_audio_handed_over_is_deleted(monkeypatch, tmp_path):
    from core.transcription import errors, message_run
    from main_window import auto_transcription
    from main_window.auto_transcription import AutoTranscriptionMixin

    made = []

    class _Run:
        resolution = None

        def __init__(self, *_args, on_finished, **_kwargs):
            self._finished = on_finished

        def start(self):
            self.prepared_handover = tmp_path / f"{len(made)}.wav"
            self.prepared_handover.write_bytes(b"x")
            made.append(self.prepared_handover)
            self._finished(None, errors.TranscriptionError(errors.INSUFFICIENT_VRAM, "x"))

        def join(self, timeout=None):
            pass

    monkeypatch.setattr(message_run, "MessageTranscription", _Run)
    monkeypatch.setattr(auto_transcription.audio_prep, "discard", lambda made: made.unlink())
    window = _window()
    window.key = b""
    window._auto_install_wide_models = lambda: ("", ())
    window._find_api_ffmpeg = window._auto_fetch_media = lambda *a: ""
    for _ in range(3):
        assert AutoTranscriptionMixin._auto_run(
            window, _audio("1"), "", "", None) == (auto_queue.RETRY, None)
    assert len(made) == 3 and list(tmp_path.iterdir()) == []


# -- Storing ------------------------------------------------------------------

def _text():
    from core.transcription.backend import TranscriptionResult

    return TranscriptionResult(
        text="oi", language="pt", language_probability=0.9, duration_seconds=5.0,
        segments=(), vad_used=True, backend="faster_whisper", model_id="base",
        device="cpu", compute_type="int8")


def test_a_message_only_the_database_holds_is_written_off_the_ui_thread():
    window = _window({(LID, "1"): _audio("1")}, owed=[(CHAT, "1")], **KEEP)
    waiting = []
    window._transcription_write_queue = type("Q", (), {"submit": staticmethod(waiting.append)})()
    window.saved()
    window.db.get_message_by_id = None  # no database call here
    window._store_auto_transcription(CHAT, "1", _text())
    del window.db.get_message_by_id
    assert window.db.written == [] and window.saved() == ["1"]
    waiting.pop()()
    [(jids, msg_id, value)] = window.db.written
    assert (jids, msg_id, value["text"]) == ([CHAT, LID], "1", "oi")
    assert window.saved() == []


def _open_panel(window, rows):
    painted = []
    window.conversations_panel = types.SimpleNamespace(
        conversation={"remoteJid": LID}, _repaint_or_repopulate=painted.extend,
        _sorted_messages=[_audio(row) for row in rows])
    return painted


def test_only_a_row_on_screen_is_redrawn():
    window = _window()
    painted = _open_panel(window, ["1"])
    window._repaint_auto_transcription(CHAT, "1")
    window._repaint_auto_transcription(CHAT, "2")  # in memory only: no rebuild
    window._repaint_auto_transcription("other@g.us", "1")
    assert painted == ["1"]


def test_a_message_loaded_while_its_text_was_written_gets_it_unless_decided():
    from core.transcription import stored

    window, value = _window(), {"text": "oi", "at": 1.0}
    painted, loaded = _open_panel(window, ["1"]), _audio("1")
    window._transcription_copies = lambda jid, msg_id: [loaded]
    window._show_late_auto_transcription(CHAT, "1", value)
    assert loaded[stored.TRANSCRIPTION_KEY]["text"] == "oi" and painted == ["1"]
    loaded[stored.TRANSCRIPTION_KEY] = stored.tombstone(5.0)  # deleted by hand meanwhile
    window._show_late_auto_transcription(CHAT, "1", value)
    assert loaded[stored.TRANSCRIPTION_KEY] == stored.tombstone(5.0) and painted == ["1"]


def test_starting_up_tells_the_queue():
    """The other half is in test_disconnect_ignores_stale_connected.py."""
    from main_window.sync import SyncMixin

    assert "_auto_queue_connected" in SyncMixin.prepare_sync.__code__.co_names


def test_a_text_that_did_not_reach_the_disk_stays_owed():
    from core.transcription import stored

    window = _window({(CHAT, "1"): _audio("1")}, owed=[(CHAT, "1")], **KEEP)
    window._transcription_copies = lambda jid, msg_id: [_audio("1")]
    window.store_message_transcription = lambda *a, **k: stored.SAVE_STORED
    window.saved()
    window._store_auto_transcription(CHAT, "1", _text())
    assert window.saved() == ["1"]
    window.rows[(CHAT, "1")] = _audio("1", **{stored.TRANSCRIPTION_KEY: {"text": "oi", "at": 1.0}})
    window._store_auto_transcription(CHAT, "1", _text())
    assert window.saved() == []


def _probe(free, total=4096):
    return type("P", (), {"free_vram_mb": free, "total_vram_mb": total})()


@pytest.mark.parametrize("policy", gpu_gate.POLICIES)
def test_a_busy_card_follows_the_choice(policy):
    answer = gpu_gate.decide(policy, "ggml-large-v3", None, probe_now=lambda: _probe(500),
                             held=lambda backend: None, sleep=lambda s: None)
    assert answer == (gpu_gate.GO if policy == gpu_gate.GPU else policy)


def test_the_card_of_an_idle_desktop_is_not_busy():
    for free in (3962, None):  # measured on a 4 GB card; not an NVIDIA one
        assert gpu_gate.decide("wait", "ggml-large-v3", None,
                               probe_now=lambda free=free: _probe(free),
                               held=lambda backend: None) == gpu_gate.GO


def test_our_own_loaded_model_is_not_another_program():
    def decided(held, free):
        return gpu_gate.decide("wait", "medium", None, probe_now=lambda: _probe(free),
                               held=lambda backend: held, sleep=lambda s: None)

    need = gpu_gate.needed_mb("medium")
    assert decided("medium", 0) == gpu_gate.GO
    # A smaller one of ours only gives back what it takes.
    assert decided("tiny", need - gpu_gate.needed_mb("tiny")) == gpu_gate.GO
    assert decided("tiny", 0) == gpu_gate.WAIT


@pytest.mark.parametrize("held, released", [("tiny", 0), ("medium", 1), (None, 0)])
def test_another_model_of_ours_goes_before_the_new_one_is_loaded(
        monkeypatch, tmp_path, held, released):
    from core.transcription import audio_prep, backend as backend_module, device, job

    done = []

    class _Backend(backend_module.TranscriptionBackend):
        resolve_device = lambda self, *_a: (device.DEVICE_CUDA, "x")
        resolve_compute_type = lambda self, *_a: types.SimpleNamespace(
            compute_type="int8", replaced=False)
        is_available = lambda self: True
        release = lambda self: done.append("released")
        load_model = lambda self, request, should_cancel=None: done.append("loaded")
        transcribe = lambda self, request, **_kwargs: None

    monkeypatch.setattr(gpu_gate, "held_model", lambda backend: held)
    noted = []
    monkeypatch.setattr(gpu_gate, "loaded_on_card", noted.append)
    run = job.TranscriptionJob(
        audio_path="", ffmpeg="", models_root=str(tmp_path), model_id="tiny",
        backend=_Backend(), on_finished=lambda *a: None,
        prepared=audio_prep.PreparedAudio(path="x.wav", duration_seconds=1.0),
        probe=lambda: device.HardwareProbe(total_ram_mb=16384, available_ram_mb=8192),
        gpu_gate=lambda *a: gpu_gate.GO)
    run.start()
    run.join(30)
    assert done[:released + 1] == ["released"] * released + ["loaded"] and noted == ["tiny"]


def test_the_model_of_the_engine_used_before_is_let_go_too(monkeypatch):
    from core.transcription import whisper_cpp_server

    done, backend = [], types.SimpleNamespace(release=lambda: done.append("backend"))
    monkeypatch.setattr(whisper_cpp_server, "running_on_card", lambda: True)
    monkeypatch.setattr(whisper_cpp_server, "stop", lambda: done.append("server"))
    gpu_gate.release_held(backend)
    assert done == ["server", "backend"]


def test_a_model_on_the_processor_does_not_hold_the_card(monkeypatch):
    from core.transcription import whisper_cpp_server
    from core.transcription.faster_whisper_backend import FasterWhisperBackend

    monkeypatch.setattr(gpu_gate, "_last_on_card", "small")
    backend = FasterWhisperBackend(model_factory=object)
    assert gpu_gate.held_model(backend) is None
    backend._model, backend._key = object(), ("d", "cpu", "int8")
    assert gpu_gate.held_model(backend) is None
    backend._key = ("d", "cuda", "float16")
    assert gpu_gate.held_model(backend) == "small"
    backend._model = None
    for on_card in (False, True):
        server = types.SimpleNamespace(
            config=types.SimpleNamespace(use_gpu=on_card), alive=lambda: True)
        monkeypatch.setattr(whisper_cpp_server, "_current", server)
        assert gpu_gate.held_model(backend) == ("small" if on_card else None)


@pytest.mark.parametrize("landing, wanted, verdict, device_used", [
    ("cuda", None, gpu_gate.GO, "cuda"), ("cuda", None, gpu_gate.CPU, "cpu"),
    ("cuda", None, gpu_gate.WAIT, None), ("cpu", "medium", gpu_gate.WAIT, None),
    ("cpu", "medium", gpu_gate.GO, "cpu"), ("cuda", "medium", gpu_gate.WAIT, None)])
def test_the_run_asks_the_gate_before_it_uses_the_card(
        tmp_path, landing, wanted, verdict, device_used):
    from core.transcription import audio_prep, backend as backend_module, device, job

    class _Backend(backend_module.TranscriptionBackend):
        used = None

        def resolve_device(self, preference, probe):
            return landing, "x"

        def resolve_compute_type(self, preference, chosen, probe):
            return types.SimpleNamespace(compute_type="int8", replaced=False)

        def load_model(self, request, should_cancel=None):
            self.used = request.device

        def is_available(self):
            return True

        def transcribe(self, request, progress=None, should_cancel=None):
            return None

    asked, ended, backend = [], [], _Backend()

    def gate(model_id, own_backend, wait):
        asked.append((model_id, own_backend))
        assert wait(0) is False  # not cancelled
        return verdict

    run = job.TranscriptionJob(
        audio_path="", ffmpeg="", models_root=str(tmp_path), model_id="tiny", backend=backend,
        prepared=audio_prep.PreparedAudio(path="x.wav", duration_seconds=1.0),
        on_finished=lambda result, error: ended.append(error),
        probe=lambda: device.HardwareProbe(total_ram_mb=16384, available_ram_mb=8192),
        gpu_gate=gate, gate_model_id=wanted)
    run.start()
    run.join(30)
    assert asked == [(wanted or "tiny", backend)] and backend.used == device_used
    assert bool(getattr(ended[0], "card_busy", False)) is (verdict == gpu_gate.WAIT)


def test_a_status_waits_for_the_card_like_a_message(monkeypatch, tmp_path):
    import contextlib

    from main_window import status_transcription

    window = _window(auto_transcribe_statuses=True)
    window._run_status_auto_transcription = types.MethodType(
        status_transcription.StatusTranscriptionMixin._run_status_auto_transcription, window)
    window._fetch_status_media = None
    monkeypatch.setattr(status_transcription._fileops, "private_temp_dir",
                        lambda prefix: contextlib.nullcontext(str(tmp_path)))
    window.answers = [(auto_queue.LATER, None)]
    window.queue.submit(("status@broadcast", "s"), ("status@broadcast", "s", _audio("s"), None))
    window.queue.drain()
    assert window.queue.pending == 1
    window.now += auto_queue.LATER_SECONDS
    window.queue.drain()
    assert window.ran == ["s", "s"] and window.queue.pending == 0


def test_quitting_writes_the_list_within_the_time_of_the_runs():
    window = _window(owed=[(CHAT, "1")], **KEEP)
    window._auto_queue_connected()
    window._submit_auto_transcription(CHAT, _audio("2"))
    window.stop_transcription_runs(timeout=5)
    assert [row[1] for row in window.db.stored] == ["1", "2"]
    assert window.queue.stopped


# -- The automatic model on a busy card ---------------------------------------

def _decided(monkeypatch, free, held=None, ram=16384, gate=True,
             installed=("tiny", "medium"), total=6144):
    """(model, model the gate is asked about) of a run with the automatic
    model, on a 6 GB card."""
    from core.transcription import device, message_run

    monkeypatch.setattr(message_run, "_whisper_cpp_cuda_installed", lambda: False)
    monkeypatch.setattr(message_run.backend_module, "resolve_backend", lambda name: None)
    monkeypatch.setattr(gpu_gate, "held_model", lambda backend: held)
    run = message_run.MessageTranscription(
        _audio("1"), {"transcription": {"model": "auto"}}, b"", "", "",
        on_finished=lambda *a: None, gpu_gate=(lambda *a: None) if gate else None,
        list_installed=lambda root: installed,
        available_backends=lambda: ("faster_whisper",),
        probe=lambda: device.HardwareProbe(
            cuda_available=True, cuda_device_count=1, compute_capability=(8, 6),
            cuda_libraries_ok=True,
            total_vram_mb=total, free_vram_mb=free, total_ram_mb=16384, available_ram_mb=ram))
    run._decide()
    return run.resolution.model_id, run._gate_model_id


def test_the_gate_is_asked_about_the_model_a_free_card_would_run(monkeypatch):
    assert _decided(monkeypatch, 5800) == ("medium", None)
    assert _decided(monkeypatch, 2300) == ("tiny", "medium")
    assert _decided(monkeypatch, 700)[1] == "medium"
    # Nothing fits anywhere now: the gate says whether that is the card.
    assert _decided(monkeypatch, 100, ram=100) == ("medium", "medium")
    # By hand nothing changes, and nobody waits.
    assert _decided(monkeypatch, 2300, gate=False) == ("tiny", None)


def test_a_model_kept_for_the_queue_is_used_again_not_a_smaller_one(monkeypatch):
    assert _decided(monkeypatch, 2300, held="medium")[0] == "medium"
    assert _decided(monkeypatch, 2300, held="tiny")[0] == "tiny"


def test_a_busy_card_is_not_a_missing_model(monkeypatch):
    """The small model that would fit beside the game is not installed."""
    for free in (4500, 3000, 1700, 700):
        assert _decided(monkeypatch, free, ram=7000, installed=("medium",)) == (
            "medium", "medium")


def test_a_model_that_only_an_empty_card_runs_is_asked_about(monkeypatch):
    for free in (4300, 700):
        assert _decided(monkeypatch, free, installed=("tiny", "large-v3"), total=8188)[
            1] == "large-v3"
    assert _decided(monkeypatch, 700, held="large-v3", installed=("large-v3",),
                    total=8188) == ("large-v3", "large-v3")


def test_an_arrival_long_gone_does_not_put_the_queue_off():
    from main_window import auto_transcription_queue as glue

    window = _window({(CHAT, "2"): _audio("2")})
    long_ago = glue.time.monotonic() - glue._WRITTEN_SECONDS
    window.queue.submit((CHAT, "1"), (CHAT, "1", None, long_ago))
    window._submit_auto_transcription(CHAT, _audio("2"))
    window.queue.drain()
    assert window.ran == ["2"] and window.queue.pending == 0


def test_wait_is_the_default():
    assert gpu_gate.policy({}) == gpu_gate.WAIT
    assert gpu_gate.policy({"transcription": {gpu_gate.SETTING: "x"}}) == gpu_gate.WAIT


def test_an_item_put_off_stays_in_front_until_the_time_passes():
    now = [0.0]
    answers = [auto_queue.LATER]
    ran = []

    def run(item):
        ran.append(item)
        return answers.pop() if answers else None

    queue = _queue(run, clock=lambda: now[0])
    queue.submit("a", "a")
    queue.submit("b", "b")
    queue.drain()
    assert ran == ["a"] and queue.submit("a", "a") == auto_queue.DUPLICATE
    now[0] = auto_queue.LATER_SECONDS + 1
    queue.drain()
    assert ran == ["a", "a", "b"]


def test_applying_the_settings_keeps_what_already_waits_or_forgets_it_all():
    window = _window({(CHAT, "1"): _audio("1")}, **KEEP)
    window.queue.submit((CHAT, "1"), (CHAT, "1", None, None))
    window.queue.submit(("status@broadcast", "2"), ("status@broadcast", "2", {}, None))
    window.transcription_settings_applied()
    assert window.saved() == ["1"]
    window.settings["transcription"][auto_queue.SETTING_RESUME_PENDING] = False
    window.transcription_settings_applied()
    assert window.saved() == []


@pytest.mark.parametrize("path", sorted(
    pathlib.Path(__file__).parents[1].glob("translations/*/LC_MESSAGES/winzapp.po")),
    ids=lambda path: path.parts[-3])
def test_each_queue_label_has_exactly_one_alt_key(path):
    keys = ("transcription_auto_resume_check", "transcription_auto_open_first_check",
            "transcription_gpu_busy_label")
    found = {entry.msgctxt: entry.msgstr for entry in polib.pofile(str(path))
             if entry.msgctxt in keys}
    assert {key: found[key].count("&") for key in keys} == dict.fromkeys(keys, 1)


def test_what_arrives_goes_before_the_old_ones_and_those_can_be_dropped():
    ran = []
    queue = _queue(ran.append, max_pending=1)
    assert queue.submit_backlog([("old1", 1), ("old2", 2), ("old1", 1)]) == ["old1", "old2"]
    assert queue.submit("new", "new") == auto_queue.ACCEPTED  # no room taken
    assert queue.backlog_waiting() == 2
    assert queue._take()[0] == "new"
    assert sorted(queue.drop_backlog()) == ["old1", "old2"]
    queue.drain()
    assert ran == []


def _database(tmp_path):
    from cryptography.fernet import Fernet

    from core.database_bridge import DatabaseBridge

    return DatabaseBridge(str(tmp_path / "d.db"), Fernet.generate_key())


def _insert(db, jid, msg_id, at, **extra):
    db.insert_message(jid, dict(_audio(msg_id, messageTimestamp=at, **extra),
                                key={"id": msg_id, "remoteJid": jid, "fromMe": False}))


def test_the_scan_finds_the_old_audio_of_the_chats_that_want_it(tmp_path):
    from core.transcription import stored

    window = _window()
    window.db = _database(tmp_path)
    try:
        for number in range(450):  # three pages, several sharing a second
            _insert(window.db, CHAT, f"m{number:03}", 1000 + number // 7)
        _insert(window.db, LID, "m000", 1000)  # the same one under its @lid
        _insert(window.db, "g@g.us", "v", 5000, messageType="videoMessage",
                message={"videoMessage": {"seconds": 5}})
        _insert(window.db, "locked@g.us", "l", 6000)
        _insert(window.db, "status@broadcast", "s", 6000)
        # Transcribed under one JID only: not offered again for the other.
        _insert(window.db, CHAT, "done", 7000)
        _insert(window.db, LID, "done", 7000,
                **{stored.TRANSCRIPTION_KEY: {"text": "oi", "at": 1.0}})
        window.locked.add("locked@g.us")
        found = window.find_untranscribed()
    finally:
        window.db.close()
    assert found[0] == ("g@g.us", "v") and len(found) == len(set(found)) == 451
    assert found[1][1] > found[-1][1]  # newest first
    assert {jid for jid, _msg_id in found} == {"g@g.us", CHAT}


def test_media_that_will_not_be_downloaded_again_is_not_asked_for(tmp_path):
    """The cleanup's refusal is spoken for a message asked for by hand; the
    queue asked for hundreds."""
    window = _window()
    window.db = _database(tmp_path)
    try:
        for msg_id in ("ok", "cleaned", "expired"):
            _insert(window.db, CHAT, msg_id, 1000)
        window.cleaned.add("cleaned")
        window._media_failed_ids = {"expired": 1.0}
        assert window.find_untranscribed() == [(CHAT, "ok")]
    finally:
        window.db.close()
    # One still on the list from the last session, or cleaned meanwhile.
    window.handle_audio_message = window.handle_media_message = lambda msg: window.said.append("no")
    assert window._auto_fetch_media(_audio("cleaned"), str(tmp_path / "none"), 0.0) is False
    assert window.said == []


def test_the_removed_ones_are_counted_as_the_question_counted_them():
    """The one being transcribed is dropped too, but it is not "removed"."""
    window = _window()
    window._auto_transcription_queue = types.SimpleNamespace(
        backlog_waiting=lambda: 2, drop_backlog=lambda: ["running", "a", "b"])
    assert window.untranscribed_waiting() == window.drop_untranscribed() == 2


def test_a_link_found_expired_is_not_offered_again(tmp_path):
    from main_window.message_rules import MediaExpiredError

    window = _window()

    def expired(msg):
        raise MediaExpiredError()

    window.handle_audio_message = expired
    assert window._auto_fetch_media(_audio("1"), str(tmp_path / "none"), 0.0) is False
    assert "1" in window._media_failed_ids


def test_the_scan_never_sorts_the_whole_history(tmp_path):
    import sqlite3

    _database(tmp_path).close()
    plans = []
    conn = sqlite3.connect(tmp_path / "d.db")

    class _Conn:
        async def execute(self, sql, values):
            plans.extend(row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql, values))
            return self

        async def fetchall(self):
            return []

    import asyncio

    from core.database import DatabaseManager

    async def _conn():
        return _Conn()

    asyncio.run(DatabaseManager.get_received_rows_of_type(
        types.SimpleNamespace(_ensure_conn=_conn), "audioMessage"))
    conn.close()
    assert plans and not [plan for plan in plans if "TEMP B-TREE" in plan], plans


def test_the_button_does_not_queue_for_a_model_that_keeps_nothing():
    window = _window({(CHAT, "1"): _audio("1")}, model="base", cache_enabled=False)
    assert window._auto_wanted_or_not(CHAT) is False
    window.queue_untranscribed([(CHAT, "1")])
    window.queue.drain()
    assert window.ran == []


class _Residency:
    def __init__(self):
        self.calls = []

    def hold(self):
        self.calls.append("hold")

    def let_go(self):
        self.calls.append("let_go")


def test_the_model_is_held_over_a_batch_and_measured_again_now_and_then():
    now = [0.0]
    batch, memory = queue_batch.Batch(clock=lambda: now[0]), _Residency()
    batch.hold(memory, 1)  # one note alone: nothing to hold
    assert memory.calls == []
    batch.hold(memory, 5)
    batch.hold(memory, 4)
    now[0] = queue_batch.RECHECK_SECONDS
    batch.hold(memory, 3)
    batch.release(memory)
    assert memory.calls == ["hold", "let_go", "hold", "let_go"]


def test_a_batch_is_said_at_the_start_now_and_then_and_at_the_end():
    now = [0.0]
    batch = queue_batch.Batch(clock=lambda: now[0])
    assert batch.starting(2) is None
    assert batch.starting(4) == (queue_batch.START, 4)
    assert batch.finished_one(3) is None
    now[0] = queue_batch.PROGRESS_SECONDS
    assert batch.starting(3) is None  # tried again, nothing progressed
    assert batch.finished_one(2) == (queue_batch.PROGRESS, 2)
    assert batch.idle(2) is None  # put off, not over
    assert batch.idle(0) == (queue_batch.DONE, 2)
    assert batch.idle(0) is None


def test_waiting_for_the_card_says_no_progress_and_counts_nothing():
    rows = {(CHAT, str(number)): _audio(str(number)) for number in range(4)}
    window = _window(rows, **{queue_batch.SETTING_ANNOUNCE: True})
    window._auto_batch = queue_batch.Batch(clock=lambda: window.now)
    window.answers = [(auto_queue.LATER, None)] * 9
    window.queue_untranscribed(list(rows))
    for _ in range(9):
        window.queue.drain()
        window.now += auto_queue.LATER_SECONDS
    assert window.said == ["transcription_batch_started 4"]
    window.queue.drain()
    assert window.said[1:] == ["transcription_batch_progress 3", "transcription_batch_done 4"]


def test_a_held_model_is_released_when_let_go():
    from core.transcription.residency import ModelResidency

    released = []
    backend = type("B", (), {"release": lambda self: released.append(True)})()
    memory = ModelResidency(slot=type("S", (), {"release_when_wanted": lambda self, f: None})())
    memory.hold()
    with memory.using(backend):
        assert memory.wants_loaded and not memory.keep_loaded
    assert released == []
    memory.let_go()
    assert released == [True] and not memory.wants_loaded


def test_the_queue_says_when_it_has_nothing_left():
    idle = []
    queue = _queue(lambda item: None, on_idle=lambda: idle.append(True))
    queue.submit("a", "a")
    queue.drain()
    assert idle == [True]


# -- The button in Settings ---------------------------------------------------

class _Page:
    """TranscriptionOptionsMixin's button over a stub window; `yes` answers its
    questions, `alive` is whether Settings is still open."""

    def __init__(self, monkeypatch, found, waiting=0, yes=True, shown=True, applied=True):
        from main_window import auto_transcription_queue as glue
        from ui.dialogs import transcription_options as options

        self._mixin, self.asked, self.calls, self.searches, self.alive = (
            options.TranscriptionOptionsMixin, [], [], [], True)
        self.main_window = main = _window()
        main.settings["transcription"][auto_queue.SETTING_AUTO_TRANSCRIBE] = applied
        main.output = self.calls.append
        main.untranscribed_waiting = lambda: waiting
        main.drop_untranscribed = lambda: self.calls.append("dropped") or waiting
        main.find_untranscribed = found
        main.queue_untranscribed = lambda keys: self.calls.append(list(keys)) or len(keys)
        self._transcription_auto_check = types.SimpleNamespace(GetValue=lambda: shown)
        self._scan_message = lambda key, **values: self.asked.append((key, values))
        self._scan_question = lambda key, **values: self.asked.append((key, values)) or yes
        monkeypatch.setattr(glue.threading, "Thread", lambda target, **_kwargs:
                            types.SimpleNamespace(start=lambda: self.searches.append(target)))

    def __bool__(self):
        return self.alive

    def _on_untranscribed_found(self, found):
        self._mixin._on_untranscribed_found(self, found)

    def press(self):
        self._mixin._on_scan_untranscribed(self, None)


def test_the_button_searches_off_the_window_once_and_asks_before_queueing(monkeypatch):
    page = _Page(monkeypatch, lambda: [(CHAT, "1"), (CHAT, "2")])
    page.press()
    page.press()  # still searching: said again, not started again
    assert page.calls == ["transcription_scan_searching"] * 2 and len(page.searches) == 1
    page.searches.pop()()
    assert page.calls[2:] == [[(CHAT, "1"), (CHAT, "2")]]
    assert page.asked == [("transcription_scan_confirm", {"count": 2}),
                          ("transcription_scan_queued", {"count": 2})]
    page.press()
    assert len(page.searches) == 1  # and it can be pressed again


def test_settings_closed_during_the_search_is_said_and_opens_no_window(monkeypatch):
    page = _Page(monkeypatch, lambda: [(CHAT, "1")])
    page.press()
    page.alive = False
    # Opened again and pressed: the same search answers the new window.
    again = _Page(monkeypatch, None)
    again.main_window = page.main_window
    again.press()
    assert again.searches == []
    page.searches.pop()()
    assert page.asked == [] and again.asked[0][0] == "transcription_scan_confirm"
    page.alive = True
    page.press()
    page.alive = False
    page.searches.append(None)
    page.calls.clear()
    page.main_window._untranscribed_listener([(CHAT, "1")])
    assert page.calls == ["transcription_scan_dropped"] and page.asked == []


def test_the_button_offers_to_remove_what_still_waits(monkeypatch):
    for yes, calls in ((True, ["dropped", "transcription_scan_removed"]), (False, [])):
        page = _Page(monkeypatch, None, waiting=3, yes=yes)
        page.press()
        assert page.asked == [("transcription_scan_remove", {"count": 3})]
        assert page.calls == calls and page.searches == []


def test_the_button_says_why_nothing_was_queued(monkeypatch):
    def broken():
        raise OSError("busy")

    for found, said in ((lambda: [], "transcription_scan_none"),
                        (broken, "transcription_scan_failed")):
        page = _Page(monkeypatch, found)
        page.press()
        page.searches.pop()()
        assert page.asked == [(said, {})]
    # What is searched is what was applied, not what is on screen.
    page = _Page(monkeypatch, None, applied=False)
    page.press()
    assert page.asked == [("transcription_scan_apply_first", {})] and page.searches == []
    # Off in general: conversations turned on in their own window still count.
    page = _Page(monkeypatch, lambda: [], shown=False, applied=False)
    page.press()
    assert len(page.searches) == 1
