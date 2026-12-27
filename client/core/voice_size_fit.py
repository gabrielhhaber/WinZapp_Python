"""Fit a recorded voice message under WhatsApp's audio upload limit.

WhatsApp refuses an audio file over 16 MB ("File size 30.26 MB exceeds the
upload limit of 16 MB for audio files"), counted in units of 1024. At the
chosen bitrate a long recording passes that: at 256 kbit/s, after about eight
and a half minutes. Such a recording is encoded at the highest bitrate that
still fits instead, never above the one the user chose.

The bitrate is first worked out from the duration; the encoded size is then
checked, because VBR Opus and the container drift from the nominal rate, and
an encode that still came out too big is redone at a rate scaled down by how
far over it went.
"""

import logging
import os
import wave

#: WhatsApp's upload limit for audio files.
VOICE_UPLOAD_LIMIT_BYTES = 16 * 1024 * 1024
#: The share of the limit the first estimate aims at, for container overhead
#: and VBR peaks.
TARGET_FRACTION = 0.97
#: The lowest rates worth encoding at: libopus's floor for speech, and AAC's.
MIN_OPUS_KBPS = 6
MIN_AAC_KBPS = 16
#: Encodes tried before the last result is handed on as it is.
MAX_ATTEMPTS = 4


def wav_duration_seconds(wav_path: str) -> float | None:
    """The duration of the WAV at *wav_path*, or None when it cannot be read."""
    try:
        with wave.open(wav_path, "rb") as wf:
            rate = wf.getframerate()
            return wf.getnframes() / rate if rate else None
    except (OSError, EOFError, wave.Error):
        return None


def fitting_bitrate_kbps(chosen_kbps: int, duration_s, minimum_kbps: int,
                         limit_bytes: int = VOICE_UPLOAD_LIMIT_BYTES) -> int:
    """The highest rate, at most *chosen_kbps*, at which *duration_s* seconds
    fit in *limit_bytes*; never below *minimum_kbps*.

    An unknown or empty duration keeps the chosen rate."""
    if not duration_s or duration_s <= 0:
        return chosen_kbps
    budget = int(limit_bytes * TARGET_FRACTION * 8 / duration_s / 1000)
    return max(minimum_kbps, min(chosen_kbps, budget))


def scaled_down_kbps(kbps: int, encoded_bytes: int, minimum_kbps: int,
                     limit_bytes: int = VOICE_UPLOAD_LIMIT_BYTES) -> int | None:
    """The rate to try after an encode at *kbps* came out *encoded_bytes* long,
    over the limit: scaled by how far over, always lower. None when *kbps* is
    already the minimum."""
    if kbps <= minimum_kbps:
        return None
    scaled = int(kbps * limit_bytes * TARGET_FRACTION / encoded_bytes)
    return max(minimum_kbps, min(scaled, kbps - 1))


def encode_to_fit(encode, wav_path: str, chosen_kbps: int, minimum_kbps: int,
                  limit_bytes: int = VOICE_UPLOAD_LIMIT_BYTES) -> str | None:
    """The path *encode(kbps)* produced for *wav_path* at the highest rate that
    fits under *limit_bytes*, or None when encoding failed.

    *encode* returns a file path or None. A file that came out too big is
    kept until a smaller one exists: when a later encode fails it is handed
    on, as is the last one when even the minimum rate is too big, so
    WhatsApp's refusal says why instead of a still larger WAV being sent."""
    duration = wav_duration_seconds(wav_path)
    kbps = fitting_bitrate_kbps(chosen_kbps, duration, minimum_kbps, limit_bytes)
    if kbps != chosen_kbps:
        logging.info("[voice_size_fit] %.0fs recording: %d kbit/s instead of %d, "
                     "to fit WhatsApp's %d-byte limit",
                     duration, kbps, chosen_kbps, limit_bytes)
    previous = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        path = encode(kbps)
        if not path:
            if previous is not None:
                logging.warning("[voice_size_fit] encoding at %d kbit/s failed; "
                                "handing on the earlier, oversized encode", kbps)
            return previous
        if previous is not None and previous != path:
            _discard(previous)
        previous = None
        try:
            size = os.path.getsize(path)
        except OSError:
            return path
        if size <= limit_bytes:
            return path
        lower = scaled_down_kbps(kbps, size, minimum_kbps, limit_bytes)
        if lower is None or attempt == MAX_ATTEMPTS:
            logging.warning("[voice_size_fit] still %d bytes at %d kbit/s; "
                            "sending as it is", size, kbps)
            return path
        logging.info("[voice_size_fit] %d bytes at %d kbit/s is over the limit; "
                     "encoding again at %d", size, kbps, lower)
        # The next encode may write to this same path (OGG), so keep the
        # bytes aside under another name until it has succeeded.
        previous = _set_aside(path)
        kbps = lower
    return previous


def _set_aside(path):
    aside = path + ".oversized"
    try:
        os.replace(path, aside)
        return aside
    except OSError:
        return path


def _discard(path):
    try:
        os.unlink(path)
    except OSError:
        pass
