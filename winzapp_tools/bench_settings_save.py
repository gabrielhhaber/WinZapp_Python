"""Measure how settings saves behave (run it on two checkouts to compare). No window is created and no real user
data is touched: everything happens in a temporary directory.

The time a call takes on the "UI thread" is the time the window would be frozen.
A slow disk is every fsync taking SLOW_DISK_SECONDS; a held file is another
thread holding the lock of global/app.json.

    uv run python winzapp_tools/bench_settings_save.py [--json out.json]
"""

import argparse
import copy
import json
import os
import statistics
import sys
import tempfile
import threading
import time
import tracemalloc
from contextlib import nullcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))

from app_settings import AppSettings  # noqa: E402
from coord_locks import app_settings_lock  # noqa: E402
from core.ai_credentials import CredentialStore  # noqa: E402
from core.utils import DEFAULT_SETTINGS  # noqa: E402
from main_window import settings as settings_module  # noqa: E402
from main_window.chats_store import ChatsStoreMixin  # noqa: E402
from main_window.window_lifecycle import WindowLifecycleMixin  # noqa: E402

DB_WRITE_SECONDS = 0.5  # stands for a slow database write
SLOW_DISK_SECONDS = 0.3  # added to every fsync

try:
    from core import write_behind
except ImportError:  # an older checkout
    write_behind = None


class _Db:
    def __init__(self):
        self.entered = threading.Event()

    def save_full_state(self, *_a, **_k):
        self.entered.set()
        time.sleep(DB_WRITE_SECONDS)  # a slow disk or a large account


try:
    from main_window.global_settings_writer import GlobalSettingsWriterMixin
except ImportError:  # an older checkout, to compare against
    class GlobalSettingsWriterMixin:
        pass

HELD_SECONDS = 2.0  # stands for another account holding app.json (up to 10 s)


class Host(settings_module.SettingsMixin, GlobalSettingsWriterMixin, ChatsStoreMixin,
           WindowLifecycleMixin):
    def __init__(self):
        self.settings = copy.deepcopy(DEFAULT_SETTINGS)
        # A long-used account: many per-chat entries.
        self.settings["cleared_chats"] = {f"{i}@s.whatsapp.net": i for i in range(500)}
        self._save_lock = threading.Lock()
        self._data_save_lock = threading.Lock()
        self._save_timer_lock = threading.Lock()
        self._save_timer = None
        self._settings_save_timer = None
        self.db = _Db()
        self.ui_thread = False  # True: measure as the wx thread of the app
        if hasattr(self, "_init_settings_write_state"):
            self._init_settings_write_state()
            self._settings_on_ui_thread = (
                lambda: self.ui_thread and not self._settings_flushing)


class Counters:
    def __init__(self):
        self.replaces = 0
        self.timers = 0
        real_replace, real_timer = os.replace, threading.Timer

        def replace(src, dst):
            if str(dst).endswith("settings.json"):
                self.replaces += 1
            return real_replace(src, dst)

        def timer(*a, **k):
            self.timers += 1
            return real_timer(*a, **k)

        os.replace = replace
        threading.Timer = timer


def stats(samples):
    ms = sorted(s * 1000 for s in samples)
    return {"median_ms": round(statistics.median(ms), 3),
            "mean_ms": round(statistics.mean(ms), 3),
            "p95_ms": round(ms[int(len(ms) * 0.95) - 1], 3),
            "max_ms": round(ms[-1], 3)}


def timed(fn):
    start = time.perf_counter()
    fn()
    return time.perf_counter() - start


def change(host, i):
    host.settings.setdefault("audio_playback", {})["audio_default_speed"] = i


def while_file_held(host, fn):
    """Seconds *fn* takes while another thread holds the shared file's lock."""
    held, done = threading.Event(), threading.Event()

    def other():
        with app_settings_lock(host._app_settings.global_dir):
            held.set()
            done.wait(HELD_SECONDS)

    thread = threading.Thread(target=other)
    thread.start()
    held.wait(5)
    try:
        return timed(fn)
    finally:
        done.set()
        thread.join()
        worker = getattr(host, "_global_worker", None)
        if worker is not None:
            worker.join()


def choose(host, i):
    host.choose_global_settings({"switch_behavior": "keep_open" if i % 2 else "single"})


def settle(host):
    """Everything queued is on disk and no writer is running."""
    was, host.ui_thread = host.ui_thread, False
    host._flush_pending_debounced_saves()
    if write_behind is not None:
        write_behind.flush_all()
    worker = getattr(host, "_global_worker", None)
    if worker is not None:
        worker.join()
    host.ui_thread = was


def window_scenarios(host, tmp, result):
    """What the window does with the shared files, on a slow disk, while
    another account holds them, and while it keeps writing them."""
    app = host._app_settings
    keys = CredentialStore(app.global_dir)
    keys.apply({"gemini": "bench-key"})

    def opening_reads(_i):
        # What opening Settings and an AI window asks of the shared files.
        for key in ("switch_behavior", "ai_media", "message_translation",
                    "transcription_models_dir", "transcription_external_models"):
            app.get(key)
        keys.saved()

    actions = {
        "settings_save": lambda i: (change(host, i), host.save_settings()),
        "settings_choice": lambda i: choose(host, i),
        "shared_value_write": lambda i: app.update(
            "ai_media", lambda old: {**old, "profile": str(i)}),
        "ai_key_save": lambda i: keys.apply({"openai": f"bench-{i}"}),
        "dialog_opening_reads": opening_reads,
    }

    def measure(prefix, around, count):
        for name, action in actions.items():
            samples = []
            for i in range(count):
                samples.append(around(lambda: action(i)))
                settle(host)
            result[f"{prefix}_{name}"] = stats(samples)

    real_fsync = os.fsync

    def slow_fsync(fd):
        time.sleep(SLOW_DISK_SECONDS)
        real_fsync(fd)

    os.fsync = slow_fsync
    try:
        measure("slow_disk", timed, 5)

        samples = []
        for i in range(5):
            change(host, i + 50000)
            host.save_settings()
            choose(host, i)
            app.update("ai_media", lambda old: {**old, "profile": "bench"})
            samples.append(timed(host._flush_pending_debounced_saves))
            settle(host)
        result["slow_disk_exit_flush_with_pending"] = stats(samples)

        # Another account writing the shared file all the time.
        stop = threading.Event()

        def other():
            while not stop.is_set():
                app_other = AppSettings(app.global_dir)
                app_other.update("call_translation", lambda old: {"n": 1})
                time.sleep(0.01)

        thread = threading.Thread(target=other)
        thread.start()
        time.sleep(0.05)
        try:
            measure("concurrent", timed, 5)
        finally:
            stop.set()
            thread.join()
    finally:
        os.fsync = real_fsync

    measure("file_held", lambda fn: while_file_held(host, fn), 3)


def run():
    result = {}
    counters = Counters()
    with tempfile.TemporaryDirectory() as tmp:
        settings_module.data_path = lambda name: os.path.join(tmp, name)
        host = Host()
        # Real saves also reconcile the install-wide keys with global/app.json.
        host._app_settings = AppSettings(os.path.join(tmp, "global"))
        host._global_settings_snapshot = {}
        host._compose_shortcuts = lambda: None
        host._shared_shortcut_mirror = lambda: {}
        if write_behind is not None:
            write_behind.on_wx_thread = lambda: (
                host.ui_thread and threading.current_thread() is threading.main_thread())
        host.save_settings()

        samples = []
        for i in range(200):
            change(host, i)
            samples.append(timed(host.save_settings))
        result["save_changed"] = stats(samples)

        counters.replaces = 0
        result["save_unchanged"] = stats([timed(host.save_settings) for _ in range(200)])
        result["writes_for_200_unchanged_saves"] = counters.replaces

        for count in (10, 1000):
            counters.replaces = 0
            start = time.perf_counter()
            for i in range(count):
                change(host, i + 1000)
                host.save_settings()
            result[f"{count}_changes_total_ms"] = round((time.perf_counter() - start) * 1000, 1)
            result[f"{count}_changes_writes"] = counters.replaces

        # The caller of save_settings() while a chat database write is running.
        samples = []
        for i in range(40):
            host.db.entered.clear()
            writer = threading.Thread(target=host.save_data, args=({}, {}))
            writer.start()
            host.db.entered.wait(5)
            change(host, i + 5000)
            samples.append(timed(host.save_settings))
            writer.join()
        result["save_during_db_write"] = stats(samples)

        # The UI thread while another account holds global/app.json.
        host.ui_thread = True
        for name, fn in (("ui_save_while_file_held", host.save_settings),
                         ("ui_choice_while_file_held", None)):
            samples = []
            for i in range(10):
                change(host, i + 7000)
                samples.append(while_file_held(host, fn or (lambda: choose(host, i))))
            result[name] = stats(samples)

        # Settings' OK: a choice plus the dialog's helpers saving several times.
        def dialog_ok(i):
            deferred = getattr(host, "deferred_settings_saves", nullcontext)
            with deferred():
                choose(host, i)
                for n in range(5):
                    change(host, i * 10 + n)
                    host.save_settings()

        samples = []
        for i in range(40):
            samples.append(timed(lambda: dialog_ok(i)))
            host._flush_pending_debounced_saves()
        result["dialog_ok_saving"] = stats(samples)
        host.ui_thread = True
        window_scenarios(host, tmp, result)
        settle(host)
        choose(host, 1)
        change(host, 8000)
        result["flush_with_pending_ms"] = round(
            timed(host._flush_pending_debounced_saves) * 1000, 2)
        host.ui_thread = False

        # A burst of background changes through the debounced path.
        counters.replaces = counters.timers = 0
        samples = []
        for i in range(200):
            change(host, i + 9000)
            samples.append(timed(lambda: host._schedule_save_settings(delay=2.0)))
        result["scheduled_call"] = stats(samples)
        result["200_scheduled_timer_threads"] = counters.timers
        result["flush_at_exit_ms"] = round(timed(host._flush_pending_debounced_saves) * 1000, 2)
        result["200_scheduled_writes"] = counters.replaces

        cpu = time.process_time()
        for i in range(200):
            change(host, i + 20000)
            host.save_settings()
        result["200_saves_cpu_ms"] = round((time.process_time() - cpu) * 1000, 1)
        tracemalloc.start()  # apart: tracing inflates the CPU time
        for i in range(200):
            change(host, i + 30000)
            host.save_settings()
        result["200_saves_peak_kib"] = round(tracemalloc.get_traced_memory()[1] / 1024)
        tracemalloc.stop()
        result["settings_file_kib"] = round(os.path.getsize(os.path.join(tmp, "settings.json")) / 1024, 1)
        result["active_threads_after"] = threading.active_count()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--json")
    args = parser.parse_args()
    output = run()
    print(json.dumps(output, indent=2))
    if args.json:
        Path(args.json).write_text(json.dumps(output, indent=2), encoding="utf-8")
