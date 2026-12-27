"""LID mapping writes made on the UI thread do not wait for the database.

Every DatabaseBridge call waits for the single SQLite connection behind
whatever a sync queued first: a small write went from 3 ms to a median of
111 ms with six sync workers on an SSD (winzapp_tools/bench_db_contention.py),
and seconds on a slow disk. on_new_message() registering a new LID mapping
made those calls on the UI thread. On the real window they now go to an
ordered writer; shutdown drains it before the database closes.
"""

import inspect
import threading
import time

from core.ordered_writer import OrderedWriter
from main_window import identity, sync, window_lifecycle
from main_window.identity import IdentityMixin, write_off_ui_thread


def _wait(predicate, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class TestOrderedWriter:
    def test_runs_in_submission_order_on_its_own_thread(self):
        writer = OrderedWriter("test-writer")
        seen = []
        for n in range(20):
            writer.submit(lambda n=n: seen.append((n, threading.current_thread().name)))
        assert writer.drain(5)
        assert [n for n, _ in seen] == list(range(20))
        assert {name for _, name in seen} == {"test-writer"}

    def test_drain_waits_for_a_slow_write_and_times_out(self):
        writer = OrderedWriter("test-writer")
        release = threading.Event()
        writer.submit(lambda: release.wait(5))
        assert writer.drain(0.05) is False
        assert writer.pending == 1
        release.set()
        assert writer.drain(5) is True
        assert writer.pending == 0

    def test_a_failing_write_does_not_stop_the_next(self):
        writer = OrderedWriter("test-writer")
        seen = []
        writer.submit(lambda: 1 / 0)
        writer.submit(lambda: seen.append("after"))
        assert writer.drain(5)
        assert seen == ["after"]

    def test_an_idle_writer_drains_at_once(self):
        assert OrderedWriter("test-writer").drain(0) is True


class _Host:
    def _write_off_ui_thread(self, persist):
        write_off_ui_thread(self, persist)


class TestWhereTheWritesRun:
    def test_without_a_writer_they_run_inline(self):
        seen = []
        _Host()._write_off_ui_thread(lambda: seen.append(threading.current_thread().name))
        assert seen == [threading.current_thread().name]

    def test_on_the_ui_thread_of_the_real_window_they_go_to_the_writer(self):
        host = _Host()
        host._identity_writer = OrderedWriter("identity-db-writes")
        release = threading.Event()
        seen = []
        started = time.monotonic()
        host._write_off_ui_thread(lambda: (release.wait(5),
                                           seen.append(threading.current_thread().name)))
        # pytest runs on the main thread, which is the UI thread in the app.
        assert time.monotonic() - started < 0.5
        release.set()
        assert _wait(lambda: seen)
        assert seen == ["identity-db-writes"]

    def test_a_worker_thread_writes_inline_even_with_a_writer(self):
        host = _Host()
        host._identity_writer = OrderedWriter("identity-db-writes")
        seen = []
        worker = threading.Thread(target=lambda: host._write_off_ui_thread(
            lambda: seen.append(threading.current_thread().name)), name="socketio-probe")
        worker.start()
        worker.join(5)
        assert seen == ["socketio-probe"]


class TestTheWiring:
    def test_both_mapping_writers_use_it(self):
        for name in ("register_jid_mapping", "_extract_lid_mapping"):
            src = inspect.getsource(getattr(IdentityMixin, name))
            assert "write_off_ui_thread(self, _persist)" in src, name

    def test_the_writer_is_created_with_the_database(self):
        src = inspect.getsource(sync)
        assert src.index('DatabaseBridge(data_path("messages.db")') < src.index(
            'OrderedWriter("identity-db-writes")')

    def test_shutdown_drains_it_before_the_database_closes(self):
        src = inspect.getsource(window_lifecycle.WindowLifecycleMixin._flush_pending_debounced_saves)
        assert "writer.drain(" in src
        perform = inspect.getsource(window_lifecycle.WindowLifecycleMixin._perform_shutdown)
        assert perform.index("self._flush_pending_debounced_saves()") < perform.index(
            "self.db.close()")

    def test_identity_imports_the_thread_check(self):
        assert identity.ui_latency.on_main_thread is not None


def test_a_learned_sender_name_clears_its_mark_through_the_writer():
    """on_new_message() -> _learn_sender_name() ran delete_unresolvable_name()
    on the UI thread for every name it learned."""
    from main_window.message_events import MessageEventsMixin
    src = inspect.getsource(MessageEventsMixin._learn_sender_name)
    assert "write_off_ui_thread(self, _persist)" in src
    body = src.split("def _persist():", 1)[0]
    assert "self.db.delete_unresolvable_name(" not in body
