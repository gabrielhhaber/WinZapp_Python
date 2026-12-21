"""A device list asked for ahead, in a thread, for a window that may need it.

Settings > Audio lists the microphones through PortAudio, which starts up for
it every time: tens to hundreds of milliseconds on the UI thread while the
page is built. PortAudio lets go of the GIL meanwhile, so the list is asked
for as soon as the settings window opens and is usually ready by the time the
page is (core/audio_devices.enumerate_input_devices() never raises).
"""

import logging
import threading


class DeviceListPrefetch:
    """`enumerate()` run once in a daemon thread; `take()` hands its list over."""

    #: Longer than PortAudio has ever needed; past it the caller lists itself.
    WAIT_SECONDS = 3.0

    def __init__(self, enumerate, start=True):
        self._enumerate = enumerate
        self._result = None
        self._taken = False
        self._done = threading.Event()
        if start:
            threading.Thread(target=self._run, daemon=True, name="device_list_prefetch").start()

    def _run(self):
        try:
            self._result = list(self._enumerate())
        except Exception:
            logging.warning("[audio] device list asked ahead failed", exc_info=True)
            self._result = None
        finally:
            self._done.set()

    def take(self, wait=WAIT_SECONDS):
        """The list, once; None when it failed, took too long or was taken
        already: the caller then lists the devices itself, fresh."""
        if self._taken or not self._done.wait(wait):
            return None
        self._taken = True
        return self._result
