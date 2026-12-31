"""How settings.json is written: core/settings_file.py and the save/schedule/
flush methods of MainWindow. Everything runs in a temporary directory, no window
is created, and no test relies on sleeping."""

import contextlib
import copy
import errno
import inspect
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app_settings import AppSettings
from coord_locks import app_settings_lock
from core import settings_file, shared_changes, write_behind
from core.ai_credentials import CredentialStore
from main_window import global_settings_writer as writer_module
from main_window import settings as settings_module
from main_window.chats_store import ChatsStoreMixin
from main_window.global_settings_writer import GlobalSettingsWriterMixin
from main_window.session_lifecycle import SessionLifecycleMixin
from main_window.window_lifecycle import WindowLifecycleMixin
from ui.dialogs.settings_dialog import SettingsDialog

CLIENT = Path(__file__).resolve().parents[1] / "client"


class _Timer:
    """threading.Timer that fires only when the test says so."""

    created = []

    def __init__(self, interval, function):
        self.interval, self.function = interval, function
        self.cancelled = False
        _Timer.created.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


def join_writer(host):
    worker = host._global_worker  # it clears the attribute as it finishes
    if worker is not None:
        worker.join(10)


class Host(settings_module.SettingsMixin, GlobalSettingsWriterMixin, ChatsStoreMixin,
           WindowLifecycleMixin):
    app_name = "WinZapp"

    def __init__(self):
        self.settings = {"general": {"language": "pt-BR"}, "audio_playback": {}}
        self._save_lock = threading.Lock()
        self._data_save_lock = threading.Lock()
        self._init_settings_write_state()
        self._save_timer_lock = threading.Lock()
        self._save_timer = None
        self._settings_save_timer = None
        self.error_sound = MagicMock()
        self.i18n = MagicMock()
        self.i18n.t.side_effect = lambda key: key


@pytest.fixture
def path(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_module, "data_path", lambda name: str(tmp_path / name))
    return tmp_path / "settings.json"


@pytest.fixture
def dialogs(monkeypatch):
    shown = []
    monkeypatch.setattr(settings_module.wx, "CallAfter", lambda *a: shown.append(a))
    return shown


@pytest.fixture
def clock(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(settings_module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


@pytest.fixture
def timers(monkeypatch, clock):
    _Timer.created = []
    monkeypatch.setattr(settings_module.threading, "Timer", _Timer)
    return _Timer.created


def stored(path):
    return json.loads(path.read_text(encoding="utf-8"))


class TestFile:
    def test_text_is_what_json_dump_with_indent_wrote(self):
        data = {"a": {"b": [1, 2.5, None, True, "š"]}, 3: "int key"}
        assert settings_file.serialize(data) == json.dumps(data, indent=4)

    def test_unchanged_content_is_not_written_again(self, tmp_path):
        target = str(tmp_path / "s.json")
        assert settings_file.write_if_changed(target, "one")
        assert not settings_file.write_if_changed(target, "one")
        assert settings_file.write_if_changed(target, "two")

    def test_a_file_changed_or_removed_behind_our_back_is_written_again(self, tmp_path):
        target = tmp_path / "s.json"
        settings_file.write_if_changed(str(target), "ours")
        target.write_text("somebody else's", encoding="utf-8")
        assert settings_file.write_if_changed(str(target), "ours")
        target.unlink()
        assert settings_file.write_if_changed(str(target), "ours")
        assert target.read_text(encoding="utf-8") == "ours"

    @pytest.mark.parametrize("call, error", [
        ("fsync", OSError(errno.ENOSPC, "disk full")),
        ("replace", PermissionError("locked by another program")),
    ])
    def test_a_failed_write_keeps_the_old_file_and_can_be_retried(
            self, tmp_path, monkeypatch, call, error):
        target = tmp_path / "s.json"
        settings_file.write_if_changed(str(target), "old")

        def fail(*_args):
            raise error

        with monkeypatch.context() as patch:
            patch.setattr(settings_file.os, call, fail)
            with pytest.raises(OSError):
                settings_file.write_if_changed(str(target), "new")
        assert target.read_text(encoding="utf-8") == "old"
        assert os.listdir(tmp_path) == ["s.json"]  # no temp file left
        assert settings_file.write_if_changed(str(target), "new")

    def test_killing_the_process_mid_save_leaves_a_whole_file(self, tmp_path):
        target = tmp_path / "s.json"
        script = (
            "import sys; sys.path.insert(0, sys.argv[1])\n"
            "from core import settings_file as f\n"
            "i = 0\n"
            "while True:\n"
            "    f.write_if_changed(sys.argv[2], f.serialize({'i': i, 'pad': 'x' * 200000}))\n"
            "    i += 1\n"
            "    if i == 3: print('writing', flush=True)\n"
        )
        # Not sys.executable: a virtual environment's is a launcher, and the kill
        # would end that one while the Python it started is still writing.
        python = getattr(sys, "_base_executable", sys.executable)
        child = subprocess.Popen([python, "-B", "-c", script, str(CLIENT), str(target)],
                                 stdout=subprocess.PIPE, text=True)
        try:
            assert child.stdout.readline().strip() == "writing"
        finally:
            child.kill()
            child.wait(10)
        assert len(stored(target)["pad"]) == 200000


class TestSave:
    def test_saving_does_not_wait_for_a_database_write(self, path):
        host = Host()
        writing, finish = threading.Event(), threading.Event()

        class Db:
            def save_full_state(self, *_a, **_k):
                writing.set()
                finish.wait(10)

        host.db = Db()
        database = threading.Thread(target=host.save_data, args=({}, {}))
        database.start()
        try:
            assert writing.wait(5)
            saver = threading.Thread(target=host.save_settings)
            saver.start()
            saver.join(5)
            assert not saver.is_alive(), "save_settings() waited for save_data()"
        finally:
            finish.set()
            database.join(5)

    def test_the_snapshot_is_encoded_in_c_in_one_go(self, path, dialogs, monkeypatch):
        # The Python encoder iterates the live dict, so a change from another
        # thread raises "dictionary changed size". json.dump uses it.
        def python_encoder(*_args, **_kwargs):
            raise AssertionError("encoded in Python")

        monkeypatch.setattr(json.encoder, "_make_iterencode", python_encoder)
        host = Host()
        host.save_settings()
        assert not dialogs
        assert stored(path)["general"] == host.settings["general"]

    def test_concurrent_saves_leave_the_newest_value(self, path, dialogs):
        host = Host()

        def work(start):
            for i in range(start, start + 50):
                host.settings["audio_playback"][str(i)] = i
                host.save_settings()

        threads = [threading.Thread(target=work, args=(n * 100,)) for n in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        assert not dialogs
        assert stored(path)["audio_playback"] == host.settings["audio_playback"]

    def test_a_failing_disk_reports_asked_saves_and_throttles_scheduled_ones(
            self, path, dialogs, monkeypatch):
        host = Host()
        host.save_settings()

        def fail(*_args):
            raise OSError(errno.ENOSPC, "disk full")

        monkeypatch.setattr(settings_file.os, "replace", fail)
        for i in range(20):
            host.settings["general"]["n"] = i
            host.save_settings()
        assert len(dialogs) == 20  # each one was asked for
        for _ in range(20):
            host.save_settings(scheduled=True)
        assert len(dialogs) == 20
        assert host._settings_unsaved

    def test_a_new_failure_after_a_recovery_is_reported_again(
            self, path, dialogs, monkeypatch):
        host = Host()

        def fail(*_args):
            raise PermissionError("locked")

        for n in range(2):
            host.settings["general"]["n"] = n * 2
            with monkeypatch.context() as patch:
                patch.setattr(settings_file.os, "replace", fail)
                host.save_settings(scheduled=True)
            host.settings["general"]["n"] = n * 2 + 1
            host.save_settings(scheduled=True)  # works
        assert len(dialogs) == 2

    def test_the_failure_is_recorded_before_the_lock_is_free(
            self, path, dialogs, monkeypatch):
        host = Host()
        seen = []
        real_lock = host._save_lock

        class Lock:
            def __enter__(self):
                real_lock.acquire()

            def __exit__(self, *_exc):
                seen.append(host._settings_unsaved)
                real_lock.release()

            locked = real_lock.locked

        def fail(*_args):
            raise PermissionError("locked")

        host._save_lock = Lock()
        monkeypatch.setattr(settings_file.os, "replace", fail)
        host.save_settings()
        assert seen == [True]


class TestScheduled:
    def test_a_burst_uses_one_timer_and_writes_the_latest_value(self, path, timers, clock):
        host = Host()
        for i in range(1000):
            host.settings["general"]["n"] = i
            host._schedule_save_settings(delay=0.5)
        assert len(timers) == 1
        assert not path.exists()
        clock[0] += 0.5
        timers[0].function()
        assert stored(path)["general"]["n"] == 999
        assert host._settings_save_timer is None

    def test_the_write_follows_the_last_change(self, path, timers, clock):
        host = Host()
        host._schedule_save_settings(delay=0.5)
        clock[0] += 0.3
        host._schedule_save_settings(delay=0.5)
        clock[0] += 0.2
        timers[0].function()  # too early: waits for the rest
        assert not path.exists()
        assert timers[1].interval == pytest.approx(0.3)
        clock[0] += 0.3
        timers[1].function()
        assert path.exists()

    def test_a_steady_stream_of_changes_cannot_put_the_write_off(self, path, timers, clock):
        host = Host()
        for _ in range(100):  # one change a second, always inside the delay
            host._schedule_save_settings()
            clock[0] += 1.0
            if host._settings_save_deadline <= clock[0]:
                timers[-1].function()
                break
        assert path.exists()
        assert clock[0] <= 100.0 + host._SETTINGS_SAVE_MAX_WAIT + 1.0

    def test_a_shorter_delay_replaces_a_longer_one_but_not_the_reverse(self, path, timers, clock):
        host = Host()
        host._schedule_save_settings()
        host._schedule_save_settings(delay=0.5)
        host._schedule_save_settings()
        assert [(t.interval, t.cancelled) for t in timers] == [(2.0, True), (0.5, False)]
        clock[0] += 0.5
        timers[0].function()  # a superseded timer that fired anyway does nothing
        assert not path.exists()

    def test_exit_writes_a_pending_change(self, path, timers):
        host = Host()
        host.settings["general"]["n"] = 1
        host._schedule_save_settings()
        host._flush_pending_debounced_saves()
        assert stored(path)["general"]["n"] == 1
        assert timers[0].cancelled

    def test_exit_retries_a_save_that_failed(self, path, dialogs, monkeypatch):
        host = Host()

        def fail(*_args):
            raise PermissionError("locked")

        with monkeypatch.context() as patch:
            patch.setattr(settings_file.os, "replace", fail)
            host.save_settings()
        host._flush_pending_debounced_saves()
        assert stored(path)["general"]["language"] == "pt-BR"

    def test_exit_waits_for_a_save_running_on_another_thread(
            self, path, timers, clock, monkeypatch):
        host = Host()
        host.settings["general"]["n"] = 7
        host._schedule_save_settings()
        inside, release = threading.Event(), threading.Event()
        real_replace = os.replace

        def slow_replace(source, target):
            inside.set()
            release.wait(10)
            real_replace(source, target)

        monkeypatch.setattr(settings_file.os, "replace", slow_replace)
        clock[0] += 2.0  # the timer is due
        writer = threading.Thread(target=timers[0].function)
        writer.start()
        assert inside.wait(5)
        flusher = threading.Thread(target=host._flush_pending_debounced_saves)
        flusher.start()
        flusher.join(0.2)
        assert flusher.is_alive(), "the flush returned before the write finished"
        release.set()
        writer.join(5)
        flusher.join(5)
        assert stored(path)["general"]["n"] == 7

    def test_exit_with_nothing_pending_writes_nothing(self, path, timers):
        host = Host()
        host.save_settings()
        before = path.stat().st_mtime_ns
        host._flush_pending_debounced_saves()
        assert path.stat().st_mtime_ns == before


def test_an_unreadable_settings_file_is_kept_before_the_defaults_replace_it(tmp_path):
    target = tmp_path / "settings.json"
    target.write_text("{broken", encoding="utf-8")
    settings_file.keep_unreadable_copy(str(target))
    assert (tmp_path / "settings.json.corrupt").read_text(encoding="utf-8") == "{broken"


def test_loading_a_broken_file_keeps_it_and_starts_from_defaults(
        tmp_path, monkeypatch, path, dialogs):
    path.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(settings_module, "resource_path", lambda *p: str(tmp_path / "none"))
    host = Host()
    host.background_mode = True  # no message box

    host.load_settings()

    assert (tmp_path / "settings.json.corrupt").read_text(encoding="utf-8") == "{broken"
    assert stored(path)["general"] == host.settings["general"]


def test_session_end_owned_elsewhere_still_writes_a_pending_setting(path, timers):
    host = Host()
    host._teardown_started_lock = threading.Lock()
    host._teardown_complete_event = threading.Event()
    host._teardown_complete_event.set()
    host._shutting_down = True  # WM_QUERYENDSESSION already ran
    host._WINDOWS_SHUTDOWN_BUDGET = 1
    host._do_save = MagicMock()
    host.settings["general"]["n"] = 3
    host._schedule_save_settings()

    SessionLifecycleMixin._run_windows_session_teardown(host, "WM_ENDSESSION")

    assert stored(path)["general"]["n"] == 3
    host._do_save.assert_not_called()  # the database is the owner's


class TestSharedFileWriter:
    """The UI thread never waits for global/app.json."""

    def window(self, tmp_path):
        host = Host()
        host._app_settings = AppSettings(str(tmp_path / "global"))
        host._app_settings.set("switch_behavior", "single")
        host.settings["general"]["switch_behavior"] = "single"
        host._global_settings_snapshot = {"switch_behavior": "single"}
        host._compose_shortcuts = lambda: None
        host._shared_shortcut_mirror = lambda: {}
        host._settings_on_ui_thread = lambda: not host._settings_flushing
        host._settings_write_may_wait = host._settings_on_ui_thread
        # These tests are about the shared file: settings.json in place.
        real_save = host.save_settings
        host.save_settings = lambda scheduled=False, durable=False: real_save(scheduled, True)
        return host

    def hold_the_file(self, host):
        """Another account's lock on app.json, held until released."""
        held, release = threading.Event(), threading.Event()

        def other():
            with app_settings_lock(host._app_settings.global_dir):
                held.set()
                release.wait(20)

        thread = threading.Thread(target=other, daemon=True)
        thread.start()
        assert held.wait(5)
        return release, thread

    def raw_choice(self, host):
        """Without the lock: waiting on it would let a writer thread finish."""
        return stored(Path(host._app_settings.global_dir) / "app.json")["switch_behavior"]

    def test_the_flush_alone_writes_a_pending_choice(self, path, tmp_path, dialogs):
        host = self.window(tmp_path)
        host._sync_global_settings = lambda: None  # the writer never got to run
        host.choose_global_settings({"switch_behavior": "keep_open"})
        host._flush_pending_settings_save()
        assert self.raw_choice(host) == "keep_open"

    def test_the_flush_covers_a_writer_that_has_not_taken_the_lock_yet(
            self, path, tmp_path, dialogs):
        host = self.window(tmp_path)
        host.settings["general"]["switch_behavior"] = "keep_open"
        host._global_worker = object()  # "owed" already cleared, lock not taken
        host._flush_global_settings()
        assert self.raw_choice(host) == "keep_open"

    def test_settings_reopened_before_the_write_show_the_choice(
            self, path, tmp_path, dialogs):
        host = self.window(tmp_path)
        host._sync_global_settings = lambda: None
        host.choose_global_settings({"switch_behavior": "keep_open"})
        assert self.raw_choice(host) == "single"
        assert host.install_wide_values()["general"]["switch_behavior"] == "keep_open"
        radios = SimpleNamespace(
            main_window=host, _install_wide_settings=lambda: host._app_settings,
            _switch_behavior_keep_open_rb=MagicMock(), _switch_behavior_single_rb=MagicMock())
        SettingsDialog._load_switch_behavior(radios)
        radios._switch_behavior_keep_open_rb.SetValue.assert_called_once_with(True)

    def while_the_file_is_read(self, host, monkeypatch, then):
        """Run *then* inside the next reconciliation, after it took stock."""
        real, ran = host._app_settings.all, []

        def read():
            current = real()
            if not ran:
                ran.append(True)
                then()
            return current

        monkeypatch.setattr(host._app_settings, "all", read)

    def test_a_choice_equal_to_the_old_value_is_not_pulled_over(
            self, path, tmp_path, dialogs, monkeypatch):
        host = self.window(tmp_path)
        host._sync_global_settings = lambda: None
        host._app_settings.set("switch_behavior", "keep_open")  # another account
        self.while_the_file_is_read(
            host, monkeypatch,
            lambda: host.choose_global_settings({"switch_behavior": "single"}))
        host._persist_global_settings()
        assert host.settings["general"]["switch_behavior"] == "single"
        assert "switch_behavior" in host._pending_global
        host._persist_global_settings()
        assert self.raw_choice(host) == "single"

    def test_a_choice_made_during_a_write_stays_pending(
            self, path, tmp_path, dialogs, monkeypatch):
        host = self.window(tmp_path)
        host._sync_global_settings = lambda: None
        host.choose_global_settings({"switch_behavior": "keep_open"})
        self.while_the_file_is_read(
            host, monkeypatch,
            lambda: host.choose_global_settings({"switch_behavior": "single"}))
        host._persist_global_settings()
        assert "switch_behavior" in host._pending_global  # the newer one
        assert host.install_wide_values()["general"]["switch_behavior"] == "single"
        host._persist_global_settings()
        assert self.raw_choice(host) == "single"

    def test_a_snapshot_written_meanwhile_is_kept(
            self, path, tmp_path, dialogs, monkeypatch):
        host = self.window(tmp_path)
        self.while_the_file_is_read(
            host, monkeypatch,
            lambda: host._global_settings_snapshot.update(switch_behavior="keep_open"))
        host._persist_global_settings()
        assert host._global_settings_snapshot["switch_behavior"] == "keep_open"

    def test_a_read_on_the_ui_thread_does_not_wait_out_another_process(
            self, path, tmp_path, dialogs):
        host = self.window(tmp_path)
        release, other = self.hold_the_file(host)
        try:
            started = time.perf_counter()
            assert host._app_settings.get_strict("switch_behavior") == "single"
            assert time.perf_counter() - started < 2
        finally:
            release.set()
            other.join(5)

    def test_a_write_outlasts_a_reader_holding_the_file(
            self, path, tmp_path, dialogs, monkeypatch):
        host = self.window(tmp_path)
        real, refused = os.replace, []

        def replace(src, dst):
            if len(refused) < 3:
                refused.append(dst)
                raise PermissionError(13, "being read")
            return real(src, dst)

        monkeypatch.setattr(os, "replace", replace)
        host._app_settings.set("switch_behavior", "keep_open")
        assert self.raw_choice(host) == "keep_open"

    def test_a_write_that_is_refused_for_good_leaves_no_temp_file(
            self, path, tmp_path, dialogs, monkeypatch):
        host = self.window(tmp_path)

        def replace(src, dst):
            raise PermissionError(13, "denied")

        monkeypatch.setattr(os, "replace", replace)
        with pytest.raises(PermissionError):
            host._app_settings.set("switch_behavior", "keep_open")
        assert not list(Path(host._app_settings.global_dir).glob("*.tmp"))

    def test_an_unlocked_read_that_meets_a_write_is_tried_again(
            self, path, tmp_path, dialogs, monkeypatch):
        host = self.window(tmp_path)
        app = host._app_settings
        real, failed = app._read_unlocked, []

        def read(strict=False):
            if len(failed) < 2:
                failed.append(True)
                raise PermissionError(13, "being replaced")
            return real(strict)

        release, other = self.hold_the_file(host)
        try:
            monkeypatch.setattr(app, "_read_unlocked", read)
            assert app.get("switch_behavior") == "single"
            assert len(failed) == 2
        finally:
            release.set()
            other.join(5)

    def stored_choice(self, host):
        return host._app_settings.get("switch_behavior")

    def test_save_and_choice_return_while_another_account_holds_the_file(
            self, path, tmp_path, dialogs):
        host = self.window(tmp_path)
        release, other = self.hold_the_file(host)
        try:
            started = time.perf_counter()
            host.choose_global_settings({"switch_behavior": "keep_open"})
            host.settings["general"]["n"] = 1
            host.save_settings()
            host.save_settings()
            took = time.perf_counter() - started
            assert took < 2  # the lock's own wait is 10 s
            assert stored(path)["general"]["n"] == 1
            worker = host._global_worker
            assert worker is not None
        finally:
            release.set()
            other.join(5)
        worker.join(10)
        assert not worker.is_alive()
        assert self.stored_choice(host) == "keep_open"
        assert not host._pending_global

    def test_the_exit_flush_finishes_the_shared_file(self, path, tmp_path, dialogs):
        host = self.window(tmp_path)
        release, other = self.hold_the_file(host)
        host.choose_global_settings({"switch_behavior": "keep_open"})
        timer = threading.Timer(0.3, release.set)
        timer.start()
        try:
            host._flush_pending_settings_save()
            assert self.raw_choice(host) == "keep_open"
        finally:
            release.set()
            other.join(5)
            timer.join(5)

    def test_a_choice_that_could_not_be_written_is_written_by_the_next_save(
            self, path, tmp_path, dialogs, monkeypatch):
        host = self.window(tmp_path)

        def refuse(*_args, **_kwargs):
            raise PermissionError("locked")

        with monkeypatch.context() as patch:
            patch.setattr(host._app_settings, "set", refuse)
            host.choose_global_settings({"switch_behavior": "keep_open"})
            join_writer(host)
        assert self.stored_choice(host) == "single"
        assert host.settings["general"]["switch_behavior"] == "keep_open"
        host.save_settings()
        join_writer(host)
        assert self.stored_choice(host) == "keep_open"

    def test_many_saves_use_at_most_one_writer_thread(self, path, tmp_path, dialogs):
        host = self.window(tmp_path)
        release, other = self.hold_the_file(host)
        before = threading.active_count()
        try:
            for n in range(200):
                host.settings["general"]["n"] = n
                host.save_settings()
            assert threading.active_count() <= before + 1
        finally:
            release.set()
            other.join(5)
        join_writer(host)


def on_the_window(host, monkeypatch):
    """As on the wx thread of a running window."""
    host._settings_on_ui_thread = lambda: not host._settings_flushing
    host._sync_global_settings = lambda: None
    monkeypatch.setattr(write_behind, "on_wx_thread", lambda: True)


def test_a_save_on_the_window_is_written_off_it_and_a_failure_reported(
        path, timers, clock, dialogs, monkeypatch):
    host = Host()
    on_the_window(host, monkeypatch)
    for n in range(5):
        host.settings["general"]["n"] = n
        host.save_settings()
    assert not path.exists()
    assert len(timers) == 1

    def fail(*_args):
        raise PermissionError("locked")

    host._settings_error_dialog_at = clock[0]  # a dialog was just shown
    monkeypatch.setattr(settings_file.os, "replace", fail)
    host._settings_on_ui_thread = lambda: False  # the timer's own thread
    timers[-1].function()
    assert len(dialogs) == 1  # asked for by the person: not swallowed by the cooldown


def test_a_durable_save_is_written_before_returning(path, dialogs, monkeypatch):
    host = Host()
    on_the_window(host, monkeypatch)
    host.settings["general"]["n"] = 8
    host.save_settings(durable=True)
    assert stored(path)["general"]["n"] == 8


def test_before_the_main_loop_runs_a_save_is_written_before_returning(path, dialogs, monkeypatch):
    """Startup reads what it saved (the Node port, the migrations)."""
    host = Host()
    on_the_window(host, monkeypatch)
    monkeypatch.setattr(write_behind, "on_wx_thread", lambda: False)
    host.settings["general"]["n"] = 8
    host.save_settings()
    assert stored(path)["general"]["n"] == 8


def test_session_end_writes_settings_before_stopping_node(path, timers, monkeypatch):
    host = Host()
    host._teardown_started_lock = threading.Lock()
    host._teardown_complete_event = threading.Event()
    host._shutting_down = False
    host._WINDOWS_SHUTDOWN_BUDGET = 1
    host._END_SESSION_UNSTICK_SECONDS = 60
    host._shutdown_audit = MagicMock()
    host.ws_client = None
    on_disk = []
    host._stop_wpp_server = lambda **_k: on_disk.append(path.exists())
    host.settings["general"]["n"] = 4
    host._schedule_save_settings()

    SessionLifecycleMixin._run_windows_session_teardown(host, "WM_QUERYENDSESSION")

    assert on_disk == [True]


def test_the_exit_flush_writes_the_held_changes_of_the_shared_files(
        path, tmp_path, dialogs, monkeypatch):
    """A normal quit ends in os._exit(), which runs no atexit."""
    host = Host()
    app = AppSettings(str(tmp_path / "global"))
    host._app_settings = app
    written = []

    def commit(timeout):
        # The writer thread is kept out: only the flush may get through.
        if threading.current_thread() is not threading.main_thread():
            raise PermissionError("locked")
        written.append(timeout)
        app._queue().done(app._queue().items())

    app._queue().add(("switch_behavior", lambda old: "keep_open"), commit)
    host._flush_pending_settings_save()
    assert written and written[0] <= write_behind.EXIT_FLUSH_SECONDS


def test_session_end_owned_elsewhere_does_not_wait_for_the_shared_files(
        path, timers, monkeypatch):
    """That wait would come out of the Windows shutdown budget."""
    host = Host()
    host._teardown_started_lock = threading.Lock()
    host._teardown_complete_event = threading.Event()
    host._teardown_complete_event.set()
    host._shutting_down = True
    host._WINDOWS_SHUTDOWN_BUDGET = 1
    host._flush_global_settings = MagicMock()
    host.settings["general"]["n"] = 6
    host._schedule_save_settings()

    SessionLifecycleMixin._run_windows_session_teardown(host, "WM_ENDSESSION")

    assert stored(path)["general"]["n"] == 6
    host._flush_global_settings.assert_not_called()


def test_the_window_reconciles_off_its_thread_and_startup_does_not(monkeypatch):
    host = Host()
    reconciled = []
    host._persist_global_settings = lambda: reconciled.append(threading.current_thread())
    host._settings_on_ui_thread = lambda: True
    monkeypatch.setattr(write_behind, "on_wx_thread", lambda: False)  # startup
    host._sync_global_settings()
    assert reconciled == [threading.current_thread()]


def test_a_save_takes_its_snapshot_between_changes_of_several_keys(path, dialogs):
    host = Host()
    saver = threading.Thread(target=host.save_settings, daemon=True)
    with host._choices_lock:                      # an import, half applied
        host.settings["general"]["a"] = 1
        saver.start()
        saver.join(0.3)
        assert saver.is_alive() and not path.exists()
        host.settings["general"]["b"] = 2
    saver.join(5)
    assert stored(path)["general"]["b"] == 2


def test_the_window_flushes_at_exit_and_hears_of_a_failed_write(monkeypatch):
    source = (Path(settings_module.__file__).parent.parent / "main.py").read_text(
        encoding="utf-8")
    assert "atexit.register(self._flush_pending_settings_save)" in source
    assert "self._report_shared_save_failures()" in source

    posted = []
    monkeypatch.setattr(write_behind, "failure_listener", None)
    monkeypatch.setattr(writer_module.wx, "CallAfter", lambda *a, **k: posted.append((a, k)))
    host = Host()
    host.output = lambda *a, **k: None
    host._report_shared_save_failures()
    write_behind.failure_listener()
    assert posted == [((host.output, "settings_shared_save_failed"), {"interrupt": True})]


def test_the_quit_writes_settings_before_stopping_node():
    source = inspect.getsource(WindowLifecycleMixin._perform_shutdown)
    assert source.index("self._write_pending_settings_file()") < source.index(
        "self._stop_wpp_server")


def test_the_exit_flush_reconciles_holding_both_locks_in_the_usual_order(
        path, tmp_path, monkeypatch):
    """_global_lock then the file lock. The other way round, the flush could sit
    out the whole timeout of a thread that holds the first and wants the second."""
    host = Host()
    host._app_settings = AppSettings(str(tmp_path / "global"))
    host._global_sync_owed = True
    seen = []

    @contextlib.contextmanager
    def file_lock(*_args, **_kwargs):
        seen.append(("file lock", host._global_lock.locked()))
        yield

    monkeypatch.setattr(writer_module, "app_settings_lock", file_lock)
    host._reconcile_global_settings = lambda explicit: seen.append(
        ("reconcile", host._global_lock.locked()))
    host._flush_global_settings()
    assert seen == [("file lock", True), ("reconcile", True)]
    assert not host._global_lock.locked()


def test_the_exit_flush_waits_once_with_a_settings_save_still_pending(
        path, tmp_path, timers, dialogs, monkeypatch):
    """Writing settings.json must not add a shared-file wait of its own."""
    monkeypatch.setattr(write_behind, "EXIT_FLUSH_SECONDS", 0.5)
    host = Host()
    host._app_settings = AppSettings(str(tmp_path / "global"))
    host._global_settings_snapshot = {}
    host._compose_shortcuts = lambda: None
    host._shared_shortcut_mirror = lambda: {}
    host.settings["general"]["n"] = 3
    host._schedule_save_settings()
    held, release = threading.Event(), threading.Event()

    def other():
        with app_settings_lock(str(tmp_path / "global")):
            held.set()
            release.wait(20)

    thread = threading.Thread(target=other, daemon=True)
    thread.start()
    assert held.wait(5)
    try:
        started = time.monotonic()
        host._flush_pending_settings_save()
        assert time.monotonic() - started < 2.0
        assert stored(path)["general"]["n"] == 3
    finally:
        release.set()
        thread.join(5)


def test_a_retried_choice_does_not_replace_a_newer_one(path, tmp_path, monkeypatch):
    """The reconciliation retried after a failure keeps the time of the choice."""
    host = Host()
    host._app_settings = AppSettings(str(tmp_path / "global"))
    host._app_settings.set("switch_behavior", "single")
    host._global_settings_snapshot = {"switch_behavior": "single"}
    host._compose_shortcuts = lambda: None
    host._shared_shortcut_mirror = lambda: {}
    host.settings.setdefault("general", {})["switch_behavior"] = "mine"
    host._note_global_changes()
    chosen = {}
    assert host._global_chosen_at("switch_behavior", "mine", chosen) < time.time()

    AppSettings(str(tmp_path / "global")).set("switch_behavior", "newer")
    monkeypatch.setattr(settings_module.wx, "CallAfter", lambda *a, **k: None)
    host._persist_global_settings()

    assert host._app_settings.get("switch_behavior") == "newer"
    assert host.settings["general"]["switch_behavior"] == "newer"
    assert not host._pending_global


def test_startup_resumes_the_removals_an_earlier_run_left(tmp_path, monkeypatch):
    host = Host()
    directory = str(tmp_path / "global")
    host._app_settings = AppSettings(directory)
    host._app_settings.set("ai_media", {"consented": ["gemini"]})
    at = time.time() + 1
    operations = [["remove", ["ai_media", "consented"], "gemini", True]]
    shared_changes.record(directory, "app.json", json.dumps(
        {"at": at, "operations": operations}).encode(), at, durable=True)

    host._resume_pending_changes()

    deadline = time.monotonic() + 10
    while shared_changes.recorded(directory, "app.json", bytes):
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert host._app_settings.get("ai_media")["consented"] == []


def test_startup_resumes_removals_only_once_the_settings_are_loaded():
    source = (Path(__file__).parent.parent / "client" / "main.py").read_text(encoding="utf-8")
    resume = source.index("self._resume_pending_changes()")
    assert source.index("self.load_settings()") < resume
    assert source.index("self.i18n.get_language()") < resume


@pytest.mark.parametrize("vault, provider", [
    ("ai_credentials", "openai"), ("translation_credentials", "grok"),
    ("local_ai_credentials", "local_" + "a" * 64)])
def test_startup_takes_a_removed_key_out_of_every_vault(tmp_path, vault, provider):
    from core.ai_credentials import VAULTS
    host = Host()
    directory = str(tmp_path / "global")
    host._app_settings = AppSettings(directory)
    assert len(VAULTS) == 3     # a new vault gets its case above
    store = {kind.basename: kind for kind in VAULTS}[vault](directory)
    store.apply({provider: "secret-key"})
    with pytest.MonkeyPatch.context() as held:
        held.setattr(write_behind, "on_wx_thread", lambda: True)
        held.setattr(write_behind, "_queues", {})
        held.setattr(write_behind.WriteQueue, "_run", lambda self: None)
        store.delete(provider)

    host._resume_pending_changes()

    deadline = time.monotonic() + 10
    while shared_changes.recorded(directory, store.data_path.name, bytes):
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert store._read() == {}


def test_forgetting_a_change_tries_again_when_the_file_is_briefly_held(tmp_path, monkeypatch):
    path = tmp_path / "gone.json"
    path.write_text("{}", encoding="utf-8")
    real_remove = os.remove
    calls = []

    def flaky(target):
        calls.append(target)
        if len(calls) < 3:
            raise PermissionError("held open")
        real_remove(target)

    monkeypatch.setattr(shared_changes.os, "remove", flaky)
    monkeypatch.setattr(shared_changes, "_FORGET_PAUSE", 0)
    shared_changes.forget(str(path))
    assert not path.exists()
    assert len(calls) == 3
