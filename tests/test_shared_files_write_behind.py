"""Writes to global/app.json and the AI key vaults from the window never wait.

"Another account" is another thread of this process holding the same lock. The
wx thread is this test's thread, made so by patching write_behind.on_wx_thread.
"""

import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app_settings import AppSettings
from coord_locks import app_settings_lock
from core import write_behind
from core.ai_credentials import (
    CredentialError, CredentialStore, TranslationCredentialStore, apply_with_translation,
)

#: Far under the second a main-thread write used to be allowed to wait, and far
#: over what a slow CI machine needs to read a small file.
PROMPT = 5.0   # "does not wait for the held lock"; a loaded CI runner stalls for seconds


@pytest.fixture
def window(monkeypatch):
    """This thread is the wx thread of a running window; nothing else is."""
    here = threading.current_thread()
    state = {"running": True}
    monkeypatch.setattr(write_behind, "on_wx_thread",
                        lambda: state["running"] and threading.current_thread() is here)
    monkeypatch.setattr(write_behind, "RETRY_DELAYS", (0.05,))
    monkeypatch.setattr(write_behind, "failure_listener", None)
    yield state


@pytest.fixture
def held_lock(tmp_path):
    """Another account holds the shared lock until release() is called."""
    held, release = threading.Event(), threading.Event()

    def other():
        with app_settings_lock(str(tmp_path)):
            held.set()
            release.wait(20)

    thread = threading.Thread(target=other, daemon=True)

    def take():
        thread.start()
        assert held.wait(5)

        def let_go():
            release.set()
            thread.join(5)
        return let_go

    yield take
    release.set()


def kept_out(timeout):
    """A commit for a held change the writer thread must not write."""
    raise PermissionError(13, "locked")


def forget(queue):
    """Drop what a test held, so no writer thread outlives it."""
    queue.done(queue.items())


def wait_until(condition, seconds=10.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "not reached in time"
        time.sleep(0.01)


def on_disk(app, key):
    """Without the lock and without the held changes."""
    return app._read_unlocked().get(key)


def timed(function):
    started = time.monotonic()
    result = function()
    assert time.monotonic() - started < PROMPT
    return result


# ── global/app.json ──────────────────────────────────────────────────────────

def test_a_write_returns_at_once_while_another_account_holds_the_file(
        tmp_path, window, held_lock):
    app = AppSettings(str(tmp_path))
    let_go = held_lock()
    done = []

    timed(lambda: app.set("switch_behavior", "keep_open"))
    value = timed(lambda: app.update("ai_media", lambda old: {**old, "enabled": True},
                                     on_done=lambda: done.append(on_disk(app, "ai_media"))))

    assert value == {"enabled": True}
    # Read back by this process before it is on disk, also by another instance.
    assert timed(lambda: AppSettings(str(tmp_path)).get("switch_behavior")) == "keep_open"
    assert timed(lambda: app.all())["ai_media"] == {"enabled": True}
    assert on_disk(app, "switch_behavior") is None and done == []

    let_go()
    wait_until(lambda: done)
    assert on_disk(app, "switch_behavior") == "keep_open"
    # Told only once the file holds it.
    assert done == [{"enabled": True}]


def test_a_read_on_the_main_thread_does_not_wait_for_another_account(tmp_path, held_lock):
    app = AppSettings(str(tmp_path))
    app.set("switch_behavior", "keep_open")
    held_lock()
    assert timed(lambda: app.get("switch_behavior")) == "keep_open"
    assert timed(lambda: app.get_strict("switch_behavior")) == "keep_open"


def test_a_later_synchronous_write_is_not_overtaken_by_a_held_one(tmp_path, window, held_lock):
    app = AppSettings(str(tmp_path))
    let_go = held_lock()
    app.set("switch_behavior", "keep_open")           # held
    app.update("ai_media", lambda old: {**old, "a": 1})
    window["running"] = False
    let_go()

    app.set("switch_behavior", "single")              # written at once

    assert on_disk(app, "switch_behavior") == "single"
    assert on_disk(app, "ai_media") == {"a": 1}       # and carried the held one
    write_behind.flush_all()
    assert on_disk(app, "switch_behavior") == "single"


def test_a_failed_write_is_reported_once_and_tried_again(tmp_path, window, monkeypatch):
    app = AppSettings(str(tmp_path))
    real_write = AppSettings._write
    attempts, reports = [], []

    def refused(self, data):
        attempts.append(1)
        if len(attempts) < 4:
            raise PermissionError(13, "locked")
        real_write(self, data)

    monkeypatch.setattr(AppSettings, "_write", refused)
    monkeypatch.setattr(write_behind, "failure_listener", lambda: reports.append(1))

    app.set("switch_behavior", "keep_open")

    wait_until(lambda: on_disk(app, "switch_behavior") == "keep_open")
    assert reports == [1]


def test_the_exit_flush_writes_what_is_still_held(tmp_path, window, monkeypatch):
    app = AppSettings(str(tmp_path))
    real_write = AppSettings._write
    broken = [True]

    def write(self, data):
        if broken[0]:
            raise PermissionError(13, "locked")
        real_write(self, data)

    monkeypatch.setattr(AppSettings, "_write", write)
    monkeypatch.setattr(write_behind, "RETRY_DELAYS", (30.0,))
    tried = threading.Event()
    monkeypatch.setattr(write_behind, "failure_listener", tried.set)
    app.set("switch_behavior", "keep_open")
    assert tried.wait(5)          # the writer is now waiting half a minute
    broken[0] = False

    write_behind.flush_all()

    assert on_disk(app, "switch_behavior") == "keep_open"


def test_a_held_change_that_cannot_be_applied_does_not_block_the_others(
        tmp_path, window, held_lock):
    app = AppSettings(str(tmp_path))
    let_go = held_lock()
    calls = []

    def breaks_the_second_time(old):
        calls.append(1)
        if len(calls) > 1:
            raise ValueError("gone")
        return {"a": 1}

    app.update("ai_media", breaks_the_second_time)
    app.set("switch_behavior", "keep_open")
    let_go()

    wait_until(lambda: on_disk(app, "switch_behavior") == "keep_open")
    # The queue is cleared after the write lands, so wait for it too.
    wait_until(lambda: app._queue().items() == [])
    assert app._queue().items() == []


@pytest.mark.parametrize("loop_running, posted", [(True, 1), (False, 0)])
def test_a_callback_is_posted_to_wx_only_while_its_main_loop_runs(
        monkeypatch, loop_running, posted):
    """Posted to a wx.App with no running loop, it would never run."""
    queued, ran = [], []
    app = SimpleNamespace(IsMainLoopRunning=lambda: loop_running)
    monkeypatch.setitem(sys.modules, "wx", SimpleNamespace(
        GetApp=lambda: app, IsMainThread=lambda: False, CallAfter=queued.append))

    write_behind.run([lambda: ran.append(1)])

    assert (len(queued), len(ran)) == (posted, 1 - posted)


# ── the AI key vaults ────────────────────────────────────────────────────────

def stored_keys(tmp_path, kind=CredentialStore):
    """What the file holds, held changes left out."""
    return kind(tmp_path)._read()


def test_saving_a_key_returns_at_once_and_is_seen_before_it_is_written(
        tmp_path, window, held_lock):
    store = CredentialStore(tmp_path)
    let_go = held_lock()

    timed(lambda: store.apply({"gemini": "key-1"}))

    assert timed(store.saved) == frozenset({"gemini"})
    assert timed(lambda: CredentialStore(tmp_path).get("gemini")) == "key-1"
    assert not store.data_path.exists()
    let_go()
    # Not data_path.exists: on Windows the file is seen while it is still being
    # renamed into place, and opening it then is refused.
    wait_until(lambda: not store._queue().items())
    assert stored_keys(tmp_path) == {"gemini": "key-1"}


def test_a_held_reset_discards_the_old_keys_and_keeps_the_new_one(
        tmp_path, window, held_lock):
    window["running"] = False
    store = CredentialStore(tmp_path)
    store.apply({"gemini": "old", "openai": "old-too"})
    old_key = store.key_path.read_bytes()
    window["running"] = True
    let_go = held_lock()

    timed(lambda: store.apply({"gemini": "new"}, reset=True))

    assert store.saved() == frozenset({"gemini"})
    assert store.get("openai") == ""
    let_go()
    wait_until(lambda: not store._queue().items())
    assert stored_keys(tmp_path) == {"gemini": "new"}
    assert store.key_path.read_bytes() != old_key


def test_a_reset_of_the_translation_keys_also_drops_one_not_written_yet(
        tmp_path, window, held_lock):
    shared = CredentialStore(tmp_path)
    translation = TranslationCredentialStore(tmp_path)
    let_go = held_lock()
    apply_with_translation(shared, {"deepl": "not-written-yet"})

    timed(lambda: apply_with_translation(shared, {}, reset=True))

    assert translation.saved() == frozenset()
    let_go()
    wait_until(lambda: not translation._queue().items())
    assert not translation.data_path.exists() and not translation.key_path.exists()


def test_a_store_that_cannot_be_read_is_reported_while_the_dialog_is_open(tmp_path, window):
    window["running"] = False
    store = CredentialStore(tmp_path)
    store.apply({"gemini": "key-1"})
    store.key_path.write_bytes(b"not a key")
    window["running"] = True

    with pytest.raises(CredentialError):
        store.apply({"openai": "key-2"})

    assert store._queue().items() == []


# ── the callers ──────────────────────────────────────────────────────────────

def test_ok_on_the_shortcuts_page_does_not_wait_for_another_account(
        tmp_path, window, monkeypatch):
    from tests.test_shared_keyboard_shortcuts import (
        CTRL_SHIFT, SECTION, _account, _answers, _key,
    )
    window["running"] = False
    account = _account(tmp_path)
    state = account.shortcut_sharing_state()
    before = dict(state["shared"])
    state["shared"] = {"main.account[1]": _key(3)}
    window["running"] = True
    held, release = threading.Event(), threading.Event()

    def other():
        with app_settings_lock(account._app_settings.global_dir):
            held.set()
            release.wait(20)

    thread = threading.Thread(target=other, daemon=True)
    thread.start()
    assert held.wait(5)

    assert timed(lambda: account.choose_keyboard_shortcuts(state, before)) is True
    # What the caller does to the page's state afterwards changes nothing.
    state["shared"]["main.account[1]"] = _key(9)

    assert _answers(account, "main.account[1]") == (CTRL_SHIFT, ord("3"))
    release.set()
    thread.join(5)
    app = account._app_settings
    wait_until(lambda: not app._queue().items())
    assert on_disk(app, SECTION) == {"main.account[1]": _key(3)}


def test_the_ai_page_writes_what_its_controls_said_at_ok(tmp_path, window, held_lock):
    """The held write runs later, on another thread: it must not read a control."""
    from tests.test_ai_media_ui_logic import PageStub
    window["running"] = False
    page = PageStub(tmp_path)
    window["running"] = True
    let_go = held_lock()
    page.enabled.SetValue(True)

    assert timed(page.apply) is True
    page.enabled.SetValue(False)
    page._order.reverse()
    order = list(reversed(page._order))

    let_go()
    wait_until(lambda: not page.app._queue().items())
    written = on_disk(page.app, "ai_media")
    assert written["enabled"] is True
    assert written["order"] == order


# ── findings of the review ───────────────────────────────────────────────────

def test_a_value_read_back_and_changed_does_not_change_what_is_written(
        tmp_path, window, held_lock):
    app = AppSettings(str(tmp_path))
    let_go = held_lock()
    app.set("call_translation", {"mine": "pt"})

    app.get("call_translation")["mine"] = "changed by a reader"

    let_go()
    wait_until(lambda: not app._queue().items())
    assert on_disk(app, "call_translation") == {"mine": "pt"}


def test_a_busy_file_is_not_replaced_by_the_held_keys_alone(tmp_path, window, monkeypatch):
    window["running"] = False
    app = AppSettings(str(tmp_path))
    app.set("switch_behavior", "keep_open")
    real_read = AppSettings._read_unlocked
    busy = [True]

    def read(self, strict=False):
        if strict and busy[0]:
            busy[0] = False
            raise PermissionError(13, "another process has it open")
        return real_read(self, strict)

    app._queue().add([["set", ["ai_media", "a"], 1, []]], kept_out)
    monkeypatch.setattr(AppSettings, "_read_unlocked", read)
    with pytest.raises(PermissionError):
        app.commit()
    app.commit()

    assert on_disk(app, "switch_behavior") == "keep_open"
    assert on_disk(app, "ai_media") == {"a": 1}


def test_a_change_written_while_the_file_is_read_is_still_in_the_value(
        tmp_path, window, held_lock, monkeypatch):
    app = AppSettings(str(tmp_path))
    let_go = held_lock()
    app.set("switch_behavior", "keep_open")
    real_read = AppSettings._read_disk

    def read(self, strict):
        data = real_read(self, strict)     # before the write
        let_go()
        self.commit()                      # written before the read returns
        return data

    monkeypatch.setattr(AppSettings, "_read_disk", read)
    assert app.get("switch_behavior") == "keep_open"


def test_a_snapshot_includes_what_is_still_held(tmp_path, window, monkeypatch):
    app = AppSettings(str(tmp_path))
    app._queue().add([["set", ["switch_behavior"], "keep_open", ["single"]]], kept_out)
    assert app.get_snapshot("switch_behavior") == "keep_open"
    forget(app._queue())


def test_keys_still_held_go_with_a_synchronous_write(tmp_path, window):
    store = CredentialStore(tmp_path)

    store._queue().add(({"gemini": "held"}, None), kept_out)
    window["running"] = False

    store.apply({"openai": "at-once"})

    assert stored_keys(tmp_path) == {"gemini": "held", "openai": "at-once"}
    assert store._queue().items() == []


def test_a_reset_discards_the_translation_vault_without_asking_what_is_in_it(
        tmp_path, window, monkeypatch):
    """Asking first can miss a key the writer thread is writing just then."""
    discarded = []
    monkeypatch.setattr(TranslationCredentialStore, "reset",
                        lambda self: discarded.append(self.data_path))
    apply_with_translation(CredentialStore(tmp_path), {}, reset=True)
    assert len(discarded) == 1


def test_a_read_between_the_two_files_of_a_reset_is_tried_again(
        tmp_path, held_lock, monkeypatch):
    CredentialStore(tmp_path).apply({"gemini": "key-1"})
    real_read = CredentialStore._read
    halfway = [True]

    def read(self):
        if halfway[0]:
            halfway[0] = False
            raise CredentialError()        # data of one vault, key of another
        return real_read(self)

    monkeypatch.setattr(CredentialStore, "_read", read)
    held_lock()
    assert CredentialStore(tmp_path).get("gemini") == "key-1"


def test_the_exit_flush_waits_once_for_all_the_files(tmp_path, window, held_lock, monkeypatch):
    monkeypatch.setattr(write_behind, "EXIT_FLUSH_SECONDS", 0.5)
    monkeypatch.setattr(write_behind, "_queues", {})
    app = AppSettings(str(tmp_path))
    store = CredentialStore(tmp_path)
    translation = TranslationCredentialStore(tmp_path)
    let_go = held_lock()
    app.set("switch_behavior", "keep_open")
    store.apply({"gemini": "a"})
    translation.apply({"deepl": "b"})

    started = time.monotonic()
    write_behind.flush_all()
    assert time.monotonic() - started < 1.2    # not 0.5 s for each of the three
    let_go()
    wait_until(lambda: not write_behind.anything_held())


def test_nothing_is_held_before_the_main_loop_runs(monkeypatch):
    app = SimpleNamespace(IsMainLoopRunning=lambda: False)
    monkeypatch.setitem(sys.modules, "wx", SimpleNamespace(
        GetApp=lambda: app, IsMainThread=lambda: True))
    assert write_behind.on_wx_thread() is False
    app.IsMainLoopRunning = lambda: True
    assert write_behind.on_wx_thread() is True


def test_a_held_change_is_written_when_the_process_ends_by_itself(tmp_path):
    """write_behind registers its own flush: sys.exit() runs no other one."""
    code = """
import sys, threading
sys.path.insert(0, sys.argv[1])
from core import write_behind
done = sys.argv[2]
def commit(timeout):
    if threading.current_thread() is not threading.main_thread():
        raise PermissionError("only the exit flush gets through")
    open(done, "w").close()
write_behind.queue_for(done).add("change", commit)
sys.exit(0)
"""
    client = Path(__file__).resolve().parents[1] / "client"
    done = tmp_path / "written"
    subprocess.run([sys.executable, "-B", "-c", code, str(client), str(done)],
                   check=True, timeout=60,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert done.exists()
