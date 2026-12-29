"""The queue's "resume on next start" list and "open conversation first"."""

from core.transcription import auto_queue, pending_store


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
    window._submit_auto_transcription = lambda jid, msg: window.submitted.append(
        msg["key"]["id"])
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
