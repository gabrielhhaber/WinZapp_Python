"""A failed incremental write never falls back to a full save inline.

The incremental writes (set_lid_mapping, upsert_contacts_batch, ...) fail
mostly because the database is slow: a 20 s DatabaseBridgeTimeout behind a
sync's writes. The fallback used to call save_data() right there, and when
the caller was a message handler that was the UI thread: a wait for
_data_save_lock, then up to 120 s of writing into the same slow queue, with
the window frozen. It now runs on a worker, and failures that arrive while it
runs ask for one more pass, not one each.
"""

import ast
import inspect
import threading
import time

from main_window import chats_store, history, identity
from main_window.chats_store import ChatsStoreMixin


class _Host:
    _save_data_in_background = ChatsStoreMixin._save_data_in_background

    def __init__(self, save):
        self.chats = {}
        self.contacts = {}
        self.save_data = save


def _wait(predicate, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_the_save_runs_on_a_named_worker_not_the_caller():
    seen = []
    host = _Host(lambda chats, contacts: seen.append(threading.current_thread().name))
    host._save_data_in_background()
    assert _wait(lambda: seen)
    assert seen == ["chats_store-fallback_full_save"]


def test_the_caller_does_not_wait_for_a_slow_save():
    release = threading.Event()
    host = _Host(lambda chats, contacts: release.wait(5))
    started = time.monotonic()
    host._save_data_in_background()
    assert time.monotonic() - started < 0.5
    release.set()
    assert _wait(lambda: not host._fallback_save_running)


def test_a_burst_of_failures_costs_one_more_pass_not_one_each():
    release = threading.Event()
    calls = []

    def save(chats, contacts):
        calls.append(1)
        if len(calls) == 1:
            release.wait(5)

    host = _Host(save)
    host._save_data_in_background()
    assert _wait(lambda: calls)
    for _ in range(10):
        host._save_data_in_background()
    release.set()
    assert _wait(lambda: not host._fallback_save_running)
    time.sleep(0.05)
    # The first pass, then one more for everything that failed meanwhile:
    # those changes may have missed the first pass's snapshot.
    assert len(calls) == 2


def test_a_failing_save_frees_the_next_one():
    calls = []

    def save(chats, contacts):
        calls.append(1)
        raise OSError("disk full")

    host = _Host(save)
    host._save_data_in_background()
    assert _wait(lambda: calls and not host._fallback_save_running)
    host._save_data_in_background()
    assert _wait(lambda: len(calls) == 2)


def _fallback_calls(module):
    """Calls of self.save_data(...) inside an `except` block of *module*."""
    tree = ast.parse(inspect.getsource(module))
    found = []
    for handler in ast.walk(tree):
        if isinstance(handler, ast.ExceptHandler):
            for node in ast.walk(handler):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "save_data"):
                    found.append(node.lineno)
    return found


def test_no_failed_write_falls_back_to_save_data_inline():
    for module in (identity, history):
        assert not _fallback_calls(module), (
            f"{module.__name__} calls save_data() in an except block; use "
            "self._save_data_in_background() so it never runs on the UI thread")
    # chats_store's only save_data() in an except block is the worker itself.
    lines = _fallback_calls(chats_store)
    source = inspect.getsource(ChatsStoreMixin._save_data_in_background)
    assert len(lines) <= 1 and "self.save_data(self.chats, self.contacts)" in source
