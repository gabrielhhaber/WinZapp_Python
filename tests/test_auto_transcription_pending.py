"""The queue's "resume on next start" list and "open conversation first"."""

import pathlib

import polib
import pytest

from core.transcription import auto_queue, gpu_gate, pending_store, queue_batch


class _Db:
    def __init__(self, stored=None):
        self.stored = stored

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


def test_a_run_still_owed_may_be_submitted_again():
    queue = _queue(lambda item: auto_queue.RETRY)
    queue.submit("k", "k")
    queue.drain()
    assert queue.submit("k", "k") == auto_queue.ACCEPTED


def test_the_options_are_off_unless_ticked():
    name = auto_queue.SETTING_RESUME_PENDING
    assert auto_queue.option_on({}, name) is False
    assert auto_queue.option_on({"transcription": {name: "yes"}}, name) is False
    assert auto_queue.option_on({"transcription": {name: True}}, name) is True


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


def _window(records, on=True):
    from main_window.auto_transcription import AutoTranscriptionMixin

    class _Window(AutoTranscriptionMixin):
        settings = {"transcription": {auto_queue.SETTING_RESUME_PENDING: on,
                                      "auto_transcribe_received": True}}

    window = _Window()
    window.db = _Db([["a@s.whatsapp.net", msg_id, 9e12] for msg_id in records])
    window.db.get_message_by_id = lambda jid, msg_id: records[msg_id]
    window.submitted = []
    window._submit_auto_transcription = (
        lambda jid, msg, backlog=False: window.submitted.append(msg["key"]["id"]))
    return window


def test_resuming_queues_old_audio_and_drops_what_is_gone(monkeypatch):
    from main_window import auto_transcription

    monkeypatch.setattr(auto_transcription.wx, "CallAfter", lambda f, *a: f(*a))
    old = {"key": {"id": "1"}, "messageType": "audioMessage", "messageTimestamp": 1,
           "message": {"audioMessage": {"seconds": 5}}}
    window = _window({"1": old, "2": None})
    window._resume_pending_transcriptions()
    assert window._pending_transcriptions.flush(5)
    assert window._pending_transcriptions.flush(5)
    assert window.submitted == ["1"]
    assert [row[1] for row in window.db.stored] == ["1"]


def test_resuming_does_nothing_with_the_option_off():
    window = _window({"1": None}, on=False)
    window._resume_pending_transcriptions()
    assert not window.submitted
    assert not hasattr(window, "_pending_transcriptions")


def _probe(free, total=4096):
    return type("P", (), {"free_vram_mb": free, "total_vram_mb": total})()


@pytest.mark.parametrize("policy", gpu_gate.POLICIES)
def test_a_busy_card_follows_the_choice(policy):
    answer = gpu_gate.decide(policy, "ggml-large-v3", None, probe_now=lambda: _probe(500),
                             held=lambda backend: False, sleep=lambda s: None)
    assert answer == (gpu_gate.GO if policy == gpu_gate.GPU else policy)


def test_the_card_of_an_idle_desktop_is_not_busy():
    for free in (3962, None):  # measured on a 4 GB card; not an NVIDIA one
        assert gpu_gate.decide("wait", "ggml-large-v3", None,
                               probe_now=lambda free=free: _probe(free),
                               held=lambda backend: False) == gpu_gate.GO


def test_our_own_loaded_model_is_not_another_program():
    assert gpu_gate.decide("wait", "ggml-large-v3", None, probe_now=lambda: _probe(0),
                           held=lambda backend: True) == gpu_gate.GO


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


def test_ticking_the_option_keeps_what_was_already_waiting():
    window = _window({}, on=True)
    queue = _queue(lambda item: None)
    queue.submit(("a@s.whatsapp.net", "1"), "x")
    queue.submit(("status@broadcast", "2"), "y")
    window._auto_transcription_queue = queue
    window.db = _Db()
    window._keep_waiting_transcriptions()
    assert window._pending_transcriptions.flush(5)
    assert [row[1] for row in window.db.stored] == ["1"]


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
    for key in ("old1", "old2"):
        assert queue.submit(key, key, backlog=True) == auto_queue.ACCEPTED
    assert queue.submit("new", "new") == auto_queue.ACCEPTED  # no room taken
    assert queue.backlog_waiting() == 2
    queue._take()  # "new" is picked first
    assert queue.drop_backlog() == ["old1", "old2"]
    queue.drain()
    assert ran == []


def test_the_scan_reads_every_page_and_skips_what_has_no_need():
    def audio(msg_id):
        return {"key": {"id": msg_id}, "messageType": "audioMessage",
                "messageTimestamp": 1, "message": {"audioMessage": {"seconds": 5}}}

    rows = [("a@s.whatsapp.net", audio(str(n))) for n in range(700)]
    rows += [("b@lid", audio("0")), ("a@s.whatsapp.net", {})]
    window = _window({})
    window.db.get_messages_of_types = (
        lambda types, limit, offset: rows[offset:offset + limit])
    assert len(window.find_untranscribed()) == 700


def test_the_database_pages_received_media_newest_first(tmp_path):
    from cryptography.fernet import Fernet

    from core.database_bridge import DatabaseBridge

    db = DatabaseBridge(str(tmp_path / "d.db"), Fernet.generate_key())
    try:
        for number, mine in ((1, False), (2, False), (3, True)):
            db.insert_message("a@s.whatsapp.net", {
                "key": {"id": str(number), "remoteJid": "a@s.whatsapp.net", "fromMe": mine},
                "messageType": "audioMessage", "messageTimestamp": number,
                "message": {"audioMessage": {"seconds": 5}}})
        pages = [db.get_messages_of_types(("audioMessage",), 1, offset) for offset in (0, 1, 2)]
    finally:
        db.close()
    assert [[msg["key"]["id"] for _jid, msg in page] for page in pages] == [["2"], ["1"], []]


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
    batch.finished_one()
    assert batch.starting(3) is None
    now[0] = queue_batch.PROGRESS_SECONDS
    assert batch.starting(3) == (queue_batch.PROGRESS, 3)
    batch.finished_one()
    assert batch.idle(2) is None  # put off, not over
    assert batch.idle(0) == (queue_batch.DONE, 2)
    assert batch.idle(0) is None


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
