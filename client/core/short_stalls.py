"""Names what held the window for a tenth of a second or more.

The UI watchdog pings once a second and only names the culprit past two
seconds, so a screen reader that keeps stumbling over holds of 100 to 900 ms
leaves a number in the log, or nothing. This probe asks four times a second and,
when the answer is late, reads where the main thread is.

A diagnosis tool: it runs only when WINZAPP_SHORT_STALLS=1 is in the
environment, because its pings are work for the loop it measures.

``held=process`` means this probe could not run either: a native call kept
Python's global lock, or the computer had no processor time to give.
``held=window`` means only the window's thread was busy. Lines hold file names,
line numbers and function names, never a value.
"""

import logging
import os
import sys
import threading
import time
import traceback

from core.stall_diagnostics import is_modal_wait

ENVIRONMENT_VARIABLE = "WINZAPP_SHORT_STALLS"
INTERVAL_SECONDS = 0.25
LATE_SECONDS = 0.1
#: The probe itself woke up this much later than it asked to.
PROCESS_HELD_SECONDS = 0.06
REPORT_GAP_SECONDS = 1.0
MAX_SAMPLES = 20
MAIN_FRAMES = 7

_WAITING_FILES = frozenset({
    "threading.py", "queue.py", "selectors.py", "socket.py", "ssl.py", "thread.py",
    "base_events.py", "windows_events.py", "subprocess.py", "connection.py", "short_stalls.py"})


def enabled(environ=None) -> bool:
    return (os.environ if environ is None else environ).get(ENVIRONMENT_VARIABLE) == "1"


def describe(frame, count=MAIN_FRAMES) -> str:
    """The innermost *count* calls of *frame*, innermost first."""
    calls = []
    while frame is not None and len(calls) < count:
        code = frame.f_code
        calls.append(f"{os.path.basename(code.co_filename)}:{frame.f_lineno} {code.co_name}")
        frame = frame.f_back
    return " < ".join(calls) or "?"


def busy_threads(frames, skip, limit=5) -> list:
    """The threads that are doing something, leaving out those that only wait."""
    found = []
    for ident, frame in frames.items():
        if ident in skip or os.path.basename(frame.f_code.co_filename) in _WAITING_FILES:
            continue
        found.append(describe(frame, 3))
    return sorted(found)[:limit]


def _add(samples, text):
    if text not in samples:
        samples.append(text)


class ShortStallProbe:
    def __init__(self, call_after, closing, main_id=None, clock=time.monotonic,
                 log=logging.warning):
        self._call_after = call_after
        self._closing = closing
        self._main_id = main_id or threading.main_thread().ident
        self._clock = clock
        self._log = log
        self._last_report = None
        self._unreported = 0

    def ping(self) -> float:
        """Ask the main loop once; report and return how late it answered."""
        answered = threading.Event()
        when = []
        started = self._clock()

        def answer():
            when.append(self._clock())
            answered.set()

        self._call_after(answer)
        main, busy, process_held, modal = [], [], False, False
        samples = 0
        asked = started
        while not answered.wait(LATE_SECONDS):
            now = self._clock()
            process_held = process_held or now - asked - LATE_SECONDS >= PROCESS_HELD_SECONDS
            if self._closing():
                return 0.0
            if samples < MAX_SAMPLES:
                samples += 1
                frames = sys._current_frames()
                if self._main_id in frames:
                    _add(main, describe(frames[self._main_id]))
                    modal = modal or is_modal_wait(
                        "".join(traceback.format_stack(frames[self._main_id], 1)))
                for text in busy_threads(frames, (self._main_id, threading.get_ident())):
                    _add(busy, text)
                del frames
            asked = self._clock()
        late = when[0] - started
        if late >= LATE_SECONDS and not modal:      # an open menu or dialog is no stall
            # The lock came back to the window first: this thread was held too.
            process_held = process_held or not samples
            self._report(late, process_held, main, busy)
        return late

    def _report(self, late, process_held, main, busy):
        now = self._clock()
        if self._last_report is not None and now - self._last_report < REPORT_GAP_SECONDS:
            self._unreported += 1
            return
        self._log("[ui-short-stall] %.0f ms held=%s skipped=%d main: %s | busy: %s",
                  late * 1000.0, "process" if process_held else "window", self._unreported,
                  " || ".join(main[:4]) or "not seen", " || ".join(busy[:6]) or "none")
        self._last_report = now
        self._unreported = 0

    def run(self):
        while not self._closing():
            try:
                self.ping()
            except Exception:
                return          # wx is going away
            time.sleep(INTERVAL_SECONDS)


def start_if_enabled(call_after, closing, environ=None):
    """The probe's thread, or None when the environment does not ask for it."""
    if not enabled(environ):
        return None
    probe = ShortStallProbe(call_after, closing)
    thread = threading.Thread(target=probe.run, name="ui-short-stalls", daemon=True)
    thread.start()
    logging.info("[ui-short-stall] started (ping every %.0f ms, late from %.0f ms).",
                 INTERVAL_SECONDS * 1000, LATE_SECONDS * 1000)
    return thread
