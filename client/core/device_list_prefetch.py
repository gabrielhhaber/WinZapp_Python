"""A device list asked for in a thread, for a window that shows it.

Settings > Audio lists the microphones through PortAudio, which starts up for
it every time: tens to hundreds of milliseconds, seconds with a driver that
hangs. The window never waits for that: it shows the saved microphone at once
and the others when they are known (ui/dialogs/input_device_choices.py).
"""

import logging
import threading
import time


class DeviceListPrefetch:
    """`enumerate()` run once in a daemon thread."""

    def __init__(self, enumerate, start=True):
        self._enumerate = enumerate
        self._result = None
        self._done = False
        self._waiting = []
        self._lock = threading.Lock()
        self._asked_at = time.monotonic()
        if start:
            threading.Thread(target=self._run, daemon=True, name="device_list_prefetch").start()

    def _run(self):
        try:
            result = list(self._enumerate())
        except Exception as exc:
            logging.warning("[audio] could not list the devices: %s", type(exc).__name__)
            result = None
        with self._lock:
            self._result = result
            self._done = True
            waiting, self._waiting = self._waiting, []
        for callback in waiting:
            callback(result)

    def take(self):
        """The list, or None while it is not known (or could not be read).
        Never waits."""
        with self._lock:
            return self._result

    def when_ready(self, callback):
        """`callback(list or None)` once the listing ends: from its thread, or
        right here when it has ended already."""
        with self._lock:
            if not self._done:
                self._waiting.append(callback)
                return
            result = self._result
        callback(result)

    def running(self):
        with self._lock:
            return not self._done

    def age(self):
        """Seconds since the list was asked for."""
        return time.monotonic() - self._asked_at
