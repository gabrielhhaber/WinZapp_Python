"""Recover the microphone after PipeWire / PulseAudio restarts.

PortAudio snapshots the device list at init. When pipewire-pulse or pulseaudio
restarts mid-session, open() fails on stale handles until PyAudio is
re-initialised. HealingPyAudio re-initialises once on a non-format error and
retries, mirroring macos/winzapp_mac/audio_mac.py.
"""

import logging

import pyaudio

_OrigPyAudio = pyaudio.PyAudio

_FORMAT_ERRORS = {
    getattr(pyaudio, "paInvalidSampleRate", -9997),
    getattr(pyaudio, "paInvalidChannelCount", -9998),
    getattr(pyaudio, "paSampleFormatNotSupported", -9994),
}


class HealingPyAudio(_OrigPyAudio):
    def __init__(self):
        super().__init__()
        self._healed_since_success = False

    def _reinitialise(self):
        from core import portaudio_session
        with portaudio_session.own_turn():
            try:
                super().terminate()
            except Exception:
                pass
            _OrigPyAudio.__init__(self)
        logging.info("[audio_linux] PortAudio re-initialised (%d devices)",
                     self.get_device_count())

    def open(self, *args, **kwargs):
        try:
            stream = super().open(*args, **kwargs)
        except Exception as exc:
            code = exc.args[1] if isinstance(exc, OSError) and len(exc.args) > 1 else None
            if code in _FORMAT_ERRORS or self._healed_since_success:
                raise
            logging.warning("[audio_linux] open failed (%s) — refreshing the device list and retrying", exc)
            self._healed_since_success = True
            self._reinitialise()
            stream = super().open(*args, **kwargs)
        self._healed_since_success = False
        return stream


def install():
    pyaudio.PyAudio = HealingPyAudio
