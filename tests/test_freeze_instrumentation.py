"""Instrumentation for UI freezes reported on some computers only.

The freezes never reproduced on a development machine, and each field log
had to be paired with questions to the user. These lines answer them from the
log: who held what the UI waited on (every thread's stack during a stall), a
database call made from the UI thread that waited, a slow speech call per
screen-reader driver, a slow message handler, and one line describing the
machine. None of them may carry a JID, a name or message text.

No wx window is opened: the watchdog is driven through a stub (see
tests/test_ui_watchdog.py) and everything else is plain Python.
"""

import asyncio
import logging
import threading
import time

import pytest
from cryptography.fernet import Fernet

import core.accessible_speech as accessible_speech
from core import environment_report, stall_diagnostics, ui_latency
from core.accessible_speech import AccessibleSpeechOutput
from core.database_bridge import DatabaseBridge
from core.ui_latency import KeyedLatencyReporter


class _Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


# ── Every thread's stack during a stall ─────────────────────────────────────

class TestAllThreadStacks:
    def test_names_each_thread_and_skips_the_ones_asked(self):
        release = threading.Event()
        worker = threading.Thread(target=release.wait, name="sync-worker-probe", daemon=True)
        worker.start()
        try:
            count, text = stall_diagnostics.all_thread_stacks(
                skip_ids=(threading.get_ident(),))
        finally:
            release.set()
            worker.join(2)
        assert "--- thread sync-worker-probe (daemon)" in text
        assert "release.wait" in text or "wait" in text
        assert "MainThread" not in text
        assert count >= 1

    def test_a_frame_without_a_thread_object_is_still_shown(self):
        frame = __import__("sys")._getframe()
        count, text = stall_diagnostics.all_thread_stacks(frames={12345: frame}, threads=[])
        assert count == 1 and "<not a threading.Thread> [12345]" in text

    def test_nothing_left_says_so(self):
        assert stall_diagnostics.all_thread_stacks(frames={}, threads=[]) == (
            0, "<no other threads>")


class TestWhenToDumpEveryThread:
    stack = '  File "x.py", line 1, in f\n    db.get_messages(jid)\n'

    def test_first_sample_of_a_stall_dumps(self):
        assert stall_diagnostics.should_dump_all(0, 2.0, self.stack)

    def test_second_dump_waits_ten_seconds(self):
        assert not stall_diagnostics.should_dump_all(1, 4.0, self.stack)
        assert stall_diagnostics.should_dump_all(1, 10.0, self.stack)

    def test_never_more_than_two_per_stall(self):
        assert not stall_diagnostics.should_dump_all(2, 600.0, self.stack)

    @pytest.mark.parametrize("call", ["dlg.ShowModal()", "wx.MessageBox(msg)",
                                      "frame.ShowWindowModal()", "self.PopupMenu(menu)"])
    def test_a_modal_dialog_is_not_a_freeze(self, call):
        stack = f'  File "x.py", line 1, in f\n    {call}\n'
        assert stall_diagnostics.is_modal_wait(stack)
        assert not stall_diagnostics.should_dump_all(0, 2.0, stack)

    def test_a_modal_call_further_up_the_stack_does_not_count(self):
        # A handler dispatched by a dialog's own loop can freeze for real.
        stack = ('  File "x.py", line 1, in f\n    dlg.ShowModal()\n'
                 '  File "y.py", line 2, in on_key\n    db.get_messages(jid)\n')
        assert not stall_diagnostics.is_modal_wait(stack)


class TestTheWatchdogWritesTheOtherThreads:
    def test_a_stall_logs_every_other_thread_once(self, monkeypatch, caplog):
        from main import MainWindow

        class _Stub:
            start_ui_watchdog = MainWindow.start_ui_watchdog
            _UI_WATCHDOG_INTERVAL = 0.02
            _UI_WATCHDOG_STALL_SECONDS = 0.05
            _UI_WATCHDOG_MAX_REPORT_GAP = 0.2

            def __init__(self):
                self._shutting_down = False

        monkeypatch.setattr("main.wx.CallAfter", lambda *a, **k: None)   # never answered
        caplog.set_level(logging.WARNING)
        release = threading.Event()
        holder = threading.Thread(target=release.wait, name="lock-holder-probe", daemon=True)
        holder.start()
        stub = _Stub()
        try:
            stub.start_ui_watchdog()
            deadline = time.monotonic() + 10
            while (not any("other threads at" in r.getMessage() for r in list(caplog.records))
                   and time.monotonic() < deadline):
                time.sleep(0.01)
            time.sleep(0.2)          # a second dump would be a mistake
        finally:
            stub._shutting_down = True
            release.set()
            for thread in threading.enumerate():
                if thread.name == "ui-watchdog":
                    thread.join(5)

        dumps = [r.getMessage() for r in caplog.records
                 if "other threads at" in r.getMessage()]
        # The second dump comes ten seconds into a stall, far past this one.
        assert len(dumps) == 1, dumps
        assert "lock-holder-probe" in dumps[0]
        assert "--- thread MainThread" not in dumps[0]
        assert "--- thread ui-watchdog" not in dumps[0]


# ── Keyed reporters ─────────────────────────────────────────────────────────

class TestKeyedLatencyReporter:
    def test_each_key_gets_its_own_line(self, caplog):
        caplog.set_level(logging.WARNING)
        reporter = KeyedLatencyReporter(0.1, "speech call ran long", clock=_Clock())
        assert reporter.record(0.3, "speak Jaws, UI thread")
        assert reporter.record(0.2, "speak NVDA, UI thread")
        texts = [r.getMessage() for r in caplog.records]
        assert "speech call ran long [speak Jaws, UI thread]" in texts[0]
        assert "speak NVDA" in texts[1]

    def test_fast_samples_write_nothing(self, caplog):
        caplog.set_level(logging.WARNING)
        assert not KeyedLatencyReporter(0.1, "x").record(0.05, "k")
        assert not caplog.records

    def test_the_same_key_is_rate_limited(self):
        clock = _Clock()
        reporter = KeyedLatencyReporter(0.1, "x", clock=clock)
        assert reporter.record(0.3, "k")
        assert not reporter.record(0.3, "k")
        clock.now += 31
        assert reporter.record(0.3, "k")

    def test_keys_past_the_cap_share_one_line(self):
        reporter = KeyedLatencyReporter(0.1, "x", clock=_Clock(), max_keys=2)
        for key in ("a", "b", "c", "d"):
            reporter.record(0.3, key)
        assert set(reporter._reporters) == {"a", "b", "other"}

    def test_the_shipped_thresholds(self):
        assert ui_latency.ui_database_reporter._threshold == ui_latency.SLOW_UI_DATABASE_SECONDS
        assert ui_latency.speech_reporter._threshold == ui_latency.SLOW_SPEECH_SECONDS
        assert (ui_latency.event_handler_reporter._threshold
                == ui_latency.SLOW_EVENT_HANDLER_SECONDS)


class TestTimedEventHandler:
    def test_keeps_the_name_the_result_and_the_errors(self):
        reporter = KeyedLatencyReporter(10.0, "x")

        @ui_latency.timed_event_handler("probe", reporter)
        def handler(value):
            """doc"""
            if value is None:
                raise ValueError("boom")
            return value * 2

        assert handler.__name__ == "handler" and handler.__doc__ == "doc"
        assert handler(2) == 4
        with pytest.raises(ValueError):
            handler(None)

    def test_a_slow_call_is_reported_under_its_name(self, caplog):
        caplog.set_level(logging.WARNING)
        reporter = KeyedLatencyReporter(0.0, "event handler ran long", clock=_Clock())

        @ui_latency.timed_event_handler("new message", reporter)
        def handler():
            return None

        handler()
        assert "event handler ran long [new message]" in caplog.records[0].getMessage()

    def test_the_message_handlers_are_timed(self):
        from main_window.message_events import MessageEventsMixin

        for name in ("on_new_message", "on_historical_message"):
            method = getattr(MessageEventsMixin, name)
            assert hasattr(method, "__wrapped__"), name
            assert method.__name__ == name


# ── Database calls from the UI thread ──────────────────────────────────────

async def slow_query():
    await asyncio.sleep(0.15)
    return "done"


async def fast_query():
    return "done"


@pytest.fixture
def bridge(tmp_path):
    b = DatabaseBridge(str(tmp_path / "test.db"), Fernet.generate_key())
    yield b
    b.close()


@pytest.fixture
def db_reporter(monkeypatch):
    reporter = KeyedLatencyReporter(ui_latency.SLOW_UI_DATABASE_SECONDS,
                                    "database call on the UI thread")
    monkeypatch.setattr(ui_latency, "ui_database_reporter", reporter)
    return reporter


class TestUiThreadDatabaseCalls:
    def test_a_slow_call_from_the_ui_thread_is_named(self, bridge, db_reporter, caplog):
        caplog.set_level(logging.WARNING)
        assert bridge._call(slow_query()) == "done"
        lines = [r.getMessage() for r in caplog.records if "database call" in r.getMessage()]
        assert len(lines) == 1
        assert "[slow_query]" in lines[0] and "other calls in flight" in lines[0]

    def test_a_fast_call_writes_nothing(self, bridge, db_reporter, caplog):
        caplog.set_level(logging.WARNING)
        bridge._call(fast_query())
        assert not [r for r in caplog.records if "database call" in r.getMessage()]

    def test_a_worker_waiting_is_not_reported(self, bridge, db_reporter, caplog):
        caplog.set_level(logging.WARNING)
        worker = threading.Thread(target=lambda: bridge._call(slow_query()))
        worker.start()
        worker.join(5)
        assert not [r for r in caplog.records if "database call" in r.getMessage()]


# ── Speech calls ────────────────────────────────────────────────────────────

class _SlowReader:
    def __init__(self):
        self.spoken = []

    def is_active(self):
        return True

    def is_system_output(self):
        return False

    def speak(self, text, **options):
        time.sleep(0.15)
        self.spoken.append(text)

    def silence(self):
        time.sleep(0.15)


class _Auto:
    def __init__(self, output):
        self.outputs = [output]

    def get_first_available_output(self):
        return self.outputs[0]


@pytest.fixture
def speech_reporter(monkeypatch):
    reporter = KeyedLatencyReporter(ui_latency.SLOW_SPEECH_SECONDS, "speech call ran long")
    monkeypatch.setattr(ui_latency, "speech_reporter", reporter)
    monkeypatch.setattr(accessible_speech, "own_process_has_foreground", lambda: True)
    return reporter


class TestSpeechCalls:
    def test_a_slow_speak_names_the_driver_and_thread_never_the_text(
            self, speech_reporter, caplog):
        caplog.set_level(logging.WARNING)
        reader = _SlowReader()
        AccessibleSpeechOutput(_Auto(reader), lambda: {}).output("segredo 5511999")
        assert reader.spoken == ["segredo 5511999"]
        text = " ".join(r.getMessage() for r in caplog.records)
        assert "speak _SlowReader, UI thread" in text
        assert "segredo" not in text and "5511999" not in text

    def test_a_slow_silence_is_reported_apart(self, speech_reporter, caplog):
        caplog.set_level(logging.WARNING)
        AccessibleSpeechOutput(_Auto(_SlowReader()), lambda: {}).silence()
        assert "silence _SlowReader" in caplog.records[0].getMessage()

    def test_a_driver_error_still_propagates_and_is_timed(self, speech_reporter):
        class _Broken(_SlowReader):
            def speak(self, text, **options):
                time.sleep(0.15)
                raise OSError("COM gone")

        with pytest.raises(OSError):
            AccessibleSpeechOutput(_Auto(_Broken()), lambda: {}).output("x")
        assert "speak _Broken, UI thread" in speech_reporter._reporters


# ── The machine ─────────────────────────────────────────────────────────────

class TestEnvironmentLine:
    def test_every_field_is_written(self):
        line = environment_report.environment_line({
            "app_version": "1.2.3", "engine": "wppconnect", "frozen": True,
            "python": "3.13.15", "windows": "10.0.26100", "cpus": 4,
            "ram_total_mb": 4096, "ram_free_mb": 300, "ram_load_pct": 93,
            "power": "battery", "drive_type": "fixed", "disk_kind": "hdd",
            "disk_bus": "sata", "disk_free_gb": 12, "screen_reader_flag": True,
            "screen_readers": ["JAWS 2024.2409.2.400"],
        })
        assert line == (
            "[environment] app=1.2.3 engine=wppconnect frozen=yes python=3.13.15 "
            "windows=10.0.26100 cpus=4 ram_total=4096MB ram_free=300MB ram_load=93% "
            "power=battery data_drive=fixed data_disk=hdd/sata data_free=12GB "
            "screen_reader_flag=on screen_readers=JAWS 2024.2409.2.400")

    def test_unknown_fields_are_question_marks(self):
        line = environment_report.environment_line({})
        assert "ram_total=?" in line and "data_disk=?/?" in line
        assert "screen_reader_flag=?" in line and "screen_readers=none running" in line

    def test_no_path_reaches_the_line(self, tmp_path):
        info = environment_report.collect(str(tmp_path), engine="neonize", app_version="9")
        line = environment_report.environment_line(info)
        assert str(tmp_path) not in line and tmp_path.name not in line
        assert "engine=neonize" in line and "app=9" in line

    def test_a_failing_probe_does_not_stop_the_line(self, monkeypatch, tmp_path):
        def _boom(*_a):
            raise OSError("no")

        monkeypatch.setattr(environment_report, "_memory", _boom)
        monkeypatch.setattr(environment_report, "_disk", _boom)
        info = environment_report.collect(str(tmp_path))
        assert info.get("ram_total_mb") is None and info.get("disk_kind") is None

    def test_it_is_written_from_a_named_worker(self, monkeypatch, caplog, tmp_path):
        caplog.set_level(logging.INFO)
        monkeypatch.setattr(environment_report, "collect", lambda *a, **k: {})
        thread = environment_report.log_in_background(str(tmp_path))
        thread.join(5)
        assert thread.name == "environment-report" and thread.daemon
        assert [r for r in caplog.records if r.getMessage().startswith("[environment]")]
