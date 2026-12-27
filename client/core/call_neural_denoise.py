"""Neural noise reduction for the outgoing call microphone.

The same DPDFNet model that cleans a voice message while it is recorded
(core/neural_noise_reduction.py, core/incremental_denoise.py), run on the
microphone of a live call as an option next to WebRTC's own noise suppressor
(core/call_audio_processing.py). The two are independent settings: the plain
one needs no download and the neural one needs the model.

The call microphone already reaches this stage as whole 10 ms frames at 48 kHz,
which is exactly one hop of the model and the model's own rate, so no
resampler is involved: ``_ChannelStream`` (the streaming core of the recording
path, with its recurrent state) is fed the frames as they come.

**Order in the chain: after the echo canceller, never before.** AEC3 needs the
microphone to still be a (filtered) copy of what the speaker played; a neural
model in front of it rewrites that signal and the canceller stops converging.
When this stage runs, WebRTC's own noise suppressor is left off so the two do
not reduce the same noise twice (call_audio.py decides that).

**Latency.** The model answers four hops late and the window adds two more
half-windows, so the cleaned audio trails the input by ``LATENCY_SAMPLES``
(60 ms at 48 kHz). The stream is primed with that much silence, so ``process``
always returns as many samples as it was given and the call's frame cadence
never changes; the first 60 ms of a call are silent. The 60 ms follows from the
constants documented in neural_noise_reduction.py (the model's 40 ms was
measured on synthetic signals only); it has not been measured on a call.

**Cost.** One model run per 10 ms on the microphone sender thread, on the
processor only (``cpu_only``): a graphics card means a process hop and a
device round trip a hundred times a second for frames this small, and a late
answer is a gap in the call. The stage watches its own load and gives up when
the model cannot keep up (``too_slow``), so the caller can fall back to
WebRTC's suppressor instead of delaying the call. ``MAX_LOAD`` and the window
are NOT validated on a target machine: conservative placeholders to be set from
real measurements.
"""

from __future__ import annotations

import importlib.util
import logging
import time

import numpy as np

from core import neural_noise_reduction as nn
# The streaming core of the recording path; reused so the two cannot drift.
from core.incremental_denoise import _ChannelStream

SAMPLE_RATE = nn.MODEL_RATE
#: Cleaned audio trails the input by this many samples (see module docstring).
LATENCY_SAMPLES = nn.WINDOW + nn.MODEL_DELAY
#: Seconds of microphone audio between two load checks.
CHECK_SECONDS = 2.0
#: Model time per second of audio above which a check counts as too slow.
MAX_LOAD = 0.7
#: Consecutive slow checks before the stage gives up.
SLOW_CHECKS = 2

STATE_READY = "ready"
STATE_TOO_SLOW = "too_slow"

#: Percentile of the per-chunk levels that stands for the noise floor.
FLOOR_PERCENTILE = 10


def _dbfs(rms: float) -> float:
    return round(float(20.0 * np.log10(max(float(rms), 1e-6))), 1)


class _LevelMeter:
    """Levels of what goes into the stage and what comes out, for the debug log.

    One RMS per chunk (a call chunk is 10 ms) on each side, kept for a window
    and read with ``report``. The overall level says little by itself, so the
    *floor* (the quiet chunks: the pauses, where only noise is left) is what
    shows the reduction: ``floor_drop_db`` is how much quieter the pauses came
    out than they went in. In a window of uninterrupted speech there are no
    pauses and the floor is speech: read it with the other numbers, not alone.
    """

    def __init__(self):
        self._before, self._after = [], []

    def add(self, before: np.ndarray, after: np.ndarray) -> None:
        self._before.append(float(np.sqrt(np.mean(np.square(before)))))
        self._after.append(float(np.sqrt(np.mean(np.square(after)))))

    def report(self):
        """The window's levels, then start a new window; None when it is empty."""
        if not self._before:
            return None
        before, after = np.asarray(self._before), np.asarray(self._after)
        self._before, self._after = [], []
        floor_in = np.percentile(before, FLOOR_PERCENTILE)
        floor_out = np.percentile(after, FLOOR_PERCENTILE)
        return {
            "in_dbfs": _dbfs(np.sqrt(np.mean(before ** 2))),
            "out_dbfs": _dbfs(np.sqrt(np.mean(after ** 2))),
            "floor_in_dbfs": _dbfs(floor_in),
            "floor_out_dbfs": _dbfs(floor_out),
            "floor_drop_db": round(_dbfs(floor_in) - _dbfs(floor_out), 1),
            "chunks": int(before.size),
        }


def is_available() -> bool:
    """Whether a call can use the neural stage: the model file and onnxruntime.

    Cheap on purpose (a file size check and an import lookup, no model load):
    call_audio.py asks it on the thread that opens the microphone, to decide
    whether WebRTC's own suppressor must stay on.
    """
    try:
        from core import noise_model
        return bool(noise_model.is_installed()) and (
            importlib.util.find_spec("onnxruntime") is not None)
    except Exception:
        logging.debug("[call_audio] neural noise reduction availability check failed",
                      exc_info=True)
        return False


def _default_loader():
    # Private instance: nothing else shares this session's recurrent state.
    return nn.NeuralDenoiser(cpu_only=True)


class CallNeuralDenoiser:
    """Streaming cleanup of the outgoing microphone, one 48 kHz mono channel.

    The model loads on the first ``process`` call, which runs on the sender
    thread: loading takes a moment and the thread that opens the microphone
    may be the UI's. ``loader`` exists for the tests.

    The load is measured in the sender thread's own CPU time, not wall-clock:
    when something else loads the machine (sharing desktop audio, issue 1233)
    and the thread is descheduled in the middle of a model run, that wait is not
    model time, and counting it dropped the stage for the rest of the call.
    """

    def __init__(self, loader=None, *, clock=time.thread_time):
        self._loader = loader or _default_loader
        self._clock = clock
        self._stream = None
        self.state = STATE_READY
        self.load = 0.0
        self._busy = 0.0
        self._audio = 0.0
        self._slow_checks = 0
        self.frames = 0
        self._fed = 0
        self._meter = _LevelMeter()

    @property
    def too_slow(self) -> bool:
        return self.state == STATE_TOO_SLOW

    def _build_stream(self) -> _ChannelStream:
        stream = _ChannelStream(self._loader(), SAMPLE_RATE)
        # The model's answer trails its input; hand that out as silence first,
        # so the output keeps up with the input sample for sample.
        stream.out_pending = np.zeros(LATENCY_SAMPLES, np.float32)
        return stream

    def process(self, samples: np.ndarray) -> np.ndarray:
        """Return the cleaned audio, as many samples as came in.

        Raises when the model fails or answers with non-finite samples; the
        caller must then stop using this stage (its recurrent state is not
        recoverable).
        """
        data = np.asarray(samples, dtype=np.float32).reshape(-1)
        if not data.size:
            return data
        if self._stream is None:
            self._stream = self._build_stream()
        stream = self._stream
        started = self._clock()
        stream.feed(data)
        out = stream.out_pending[:data.size]
        stream.out_pending = stream.out_pending[data.size:]
        self._account(self._clock() - started, data.size)
        if not np.isfinite(out).all():
            raise ValueError("the model produced non-finite samples")
        out = np.clip(out, -1.0, 1.0)
        # Levels only when the log is at DEBUG: nothing is measured, kept or
        # written for an ordinary user. The priming silence is not measured.
        if self._fed >= LATENCY_SAMPLES and logging.getLogger().isEnabledFor(logging.DEBUG):
            self._meter.add(data, out)
        self._fed += data.size
        self.frames += data.size // (SAMPLE_RATE // 100)
        return out

    def levels(self):
        """Levels since the last call (see _LevelMeter); None when none were measured.

        Measured only while the log level is DEBUG (Settings > Advanced).
        """
        return self._meter.report()

    def _account(self, seconds: float, samples: int) -> None:
        self._busy += seconds
        self._audio += samples / SAMPLE_RATE
        if self._audio < CHECK_SECONDS:
            return
        self.load = self._busy / self._audio
        self._slow_checks = self._slow_checks + 1 if self.load > MAX_LOAD else 0
        self._busy = self._audio = 0.0
        if self._slow_checks >= SLOW_CHECKS:
            self.state = STATE_TOO_SLOW

    def diagnostics(self) -> dict:
        """What the stage is doing, for the call log."""
        provider = ""
        if self._stream is not None:
            provider = getattr(self._stream.d, "provider", "")
        return {
            "engine": "dpdfnet2",
            "provider": provider,
            "state": self.state,
            "load": round(self.load, 2),
            "latency_ms": LATENCY_SAMPLES * 1000 // SAMPLE_RATE,
            "frames": self.frames,
        }
