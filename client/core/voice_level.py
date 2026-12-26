"""How loud a recorded voice message is, so a silent one never leaves unnoticed.

A voice message with no sound looks sent like any other: the only one who can
tell is the person on the other side. So the level of the recording is measured
when it is about to go out (chat and status), logged, and a silent one is said
out loud. Noise reduction is checked too: if it leaves nothing of a recording
that had sound, the recording goes out as it was made.
"""

import numpy as np

from core.voice_recording_mode import prepare_voice_pcm
from core.voice_stereo import drop_empty_side

#: Peak of a 16-bit recording at or below this carries no sound (-60 dBFS).
SILENT_PEAK = 32
#: From this peak (about -30 dBFS) there was something to hear, not just the
#: noise floor of an idle microphone.
AUDIBLE_PEAK = 1000

#: Verdicts of level_verdict().
AUDIBLE = "audible"
SILENT = "silent"
ERASED = "erased"


def pcm_peak(chunks) -> int:
    """Highest swing of little-endian int16 PCM given as byte chunks: half the
    distance between the extremes of each, so a dead input sitting at a DC
    offset still reads as silent."""
    peak = 0
    for chunk in chunks:
        samples = np.frombuffer(chunk, dtype="<i2", count=len(chunk) // 2)
        if samples.size:
            peak = max(peak, (int(samples.max()) - int(samples.min()) + 1) // 2)
    return peak


def level_verdict(recorded_peak: int, final_peak: int) -> str:
    """AUDIBLE, SILENT (nothing to hear) or ERASED (the recording had sound and
    the processing left none)."""
    if final_peak > SILENT_PEAK:
        return AUDIBLE
    return ERASED if recorded_peak >= AUDIBLE_PEAK else SILENT


def as_recorded(frames, captured_channels, mode, stereo_out):
    """(pcm, channels) of the recording without noise reduction, with the same
    channel choice the send makes."""
    pcm, channels = prepare_voice_pcm(b"".join(frames), captured_channels, mode)
    if stereo_out and mode == "auto":
        pcm, channels = drop_empty_side(pcm, channels)
    return pcm, channels
