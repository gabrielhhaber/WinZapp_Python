"""The two lighter noise reducers for voice notes: WebRTC and SpeexDSP.

Both work on the whole recording at send time, one channel at a time, and
keep the length of the audio. They sit between the old noise gate and the
neural model:

- "webrtc": the noise suppressor of WebRTC's audio processing module, the same
  one the call microphone uses (core/call_audio_processing.py).
- "speex": the preprocessor of the SpeexDSP library (denoise only: no gain
  control, no voice detection), loaded from its shared library.

Either one raises when it cannot run, so the caller can fall back to the
noise gate and say so.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
import sys
import threading

import numpy as np

from core.neural_noise_reduction import _convert

WEBRTC_RATE = 48_000
WEBRTC_FRAME = WEBRTC_RATE // 100  # the module only takes 10 ms frames

# speex_preprocess_ctl requests (speex_preprocess.h)
_SET_DENOISE = 0
_SET_NOISE_SUPPRESS = 18
SPEEX_SUPPRESS_DB = -25
SPEEX_FRAME_MS = 20

_speex_lock = threading.Lock()
_speex_lib = None


def _library_candidates() -> list[str]:
    names = ["libspeexdsp-1.dll", "libspeexdsp.dll"] if sys.platform == "win32" else (
        ["libspeexdsp.dylib"] if sys.platform == "darwin" else ["libspeexdsp.so.1", "libspeexdsp.so"])
    here = os.path.dirname(os.path.abspath(__file__))
    folders = [os.path.join(os.path.dirname(here), "lib")]
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        folders = [os.path.join(base, "lib"), os.path.join(os.path.dirname(sys.executable), "lib")] + folders
    for folder in folders:
        if os.path.isdir(folder) and hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(folder)
            except OSError:
                pass
    found = [os.path.join(f, n) for f in folders for n in names if os.path.isfile(os.path.join(f, n))]
    found += names
    system = ctypes.util.find_library("speexdsp")
    if system:
        found.append(system)
    return found


def _load_speex():
    global _speex_lib
    with _speex_lock:
        if _speex_lib is not None:
            return _speex_lib
        last = None
        for candidate in _library_candidates():
            try:
                lib = ctypes.CDLL(candidate)
                lib.speex_preprocess_state_init.restype = ctypes.c_void_p
                lib.speex_preprocess_state_init.argtypes = [ctypes.c_int, ctypes.c_int]
                lib.speex_preprocess_ctl.restype = ctypes.c_int
                lib.speex_preprocess_ctl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
                lib.speex_preprocess_run.restype = ctypes.c_int
                lib.speex_preprocess_run.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int16)]
                lib.speex_preprocess_state_destroy.restype = None
                lib.speex_preprocess_state_destroy.argtypes = [ctypes.c_void_p]
                _speex_lib = lib
                return lib
            except (OSError, AttributeError) as exc:
                last = exc
        raise RuntimeError(f"the SpeexDSP library could not be loaded: {last}")


def speex_available() -> bool:
    try:
        _load_speex()
        return True
    except Exception:
        return False


def _speex_channel(samples: np.ndarray, rate: int) -> np.ndarray:
    """One channel of int16 samples through the Speex preprocessor."""
    lib = _load_speex()
    frame = rate * SPEEX_FRAME_MS // 1000
    state = lib.speex_preprocess_state_init(frame, rate)
    if not state:
        raise RuntimeError("the Speex preprocessor could not be created")
    try:
        on = ctypes.c_int(1)
        lib.speex_preprocess_ctl(state, _SET_DENOISE, ctypes.byref(on))
        level = ctypes.c_int(SPEEX_SUPPRESS_DB)
        lib.speex_preprocess_ctl(state, _SET_NOISE_SUPPRESS, ctypes.byref(level))
        out = samples.astype(np.int16, copy=True)
        total = (out.size // frame) * frame
        buffer = (ctypes.c_int16 * frame)()
        for start in range(0, total, frame):
            ctypes.memmove(buffer, out[start:start + frame].ctypes.data, frame * 2)
            lib.speex_preprocess_run(state, buffer)
            out[start:start + frame] = np.ctypeslib.as_array(buffer)
        return out
    finally:
        lib.speex_preprocess_state_destroy(state)


def _webrtc_channel(samples: np.ndarray, rate: int) -> np.ndarray:
    """One channel of int16 samples through WebRTC's noise suppressor."""
    from livekit import rtc

    apm = rtc.AudioProcessingModule(noise_suppression=True, high_pass_filter=False)
    pcm = samples.astype(np.float32) / 32768.0
    if rate != WEBRTC_RATE:
        pcm = _convert(pcm, rate, WEBRTC_RATE)
    length = pcm.size
    padded = np.concatenate((pcm, np.zeros((-length) % WEBRTC_FRAME, dtype=np.float32)))
    out = np.empty_like(padded)
    for start in range(0, padded.size, WEBRTC_FRAME):
        block = (np.clip(padded[start:start + WEBRTC_FRAME], -1.0, 1.0) * 32767.0).astype("<i2")
        frame = rtc.AudioFrame(bytearray(block.tobytes()), WEBRTC_RATE, 1, WEBRTC_FRAME)
        apm.process_stream(frame)
        out[start:start + WEBRTC_FRAME] = np.frombuffer(bytes(frame.data), dtype="<i2") / 32768.0
    out = out[:length]
    if rate != WEBRTC_RATE:
        out = _convert(out, WEBRTC_RATE, rate, samples.size)
    return np.clip(out * 32767.0, -32768.0, 32767.0).round().astype(np.int16)


def reduce_classic_noise(audio: bytes, rate: int, channels: int, engine: str) -> bytes:
    """Interleaved little-endian PCM16 in, the same layout and length out."""
    if engine not in ("webrtc", "speex"):
        raise ValueError(f"unknown engine: {engine}")
    frame_bytes = 2 * channels
    frames = len(audio) // frame_bytes
    if not frames:
        return audio
    data = np.frombuffer(audio, dtype="<i2", count=frames * channels).reshape(frames, channels)
    work = _webrtc_channel if engine == "webrtc" else _speex_channel
    cleaned = np.stack([work(np.ascontiguousarray(data[:, c]), rate) for c in range(channels)], axis=1)
    logging.info("[noise_reduction] %s reduction done (%d frames, %d Hz, %d ch)", engine, frames, rate, channels)
    return cleaned.astype("<i2").tobytes() + audio[frames * frame_bytes:]
