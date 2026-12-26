"""How loud a recorded voice message is, so a silent one never leaves unnoticed.

A voice message with no sound looks sent like any other: the only one who can
tell is the person on the other side. So the level of the recording is measured
when it is about to go out (chat and status), logged, and a silent one is said
out loud. Noise reduction is checked too: one that leaves nothing of a recording
that had sound counts as failed.
"""

import numpy as np

#: Peak of a 16-bit recording at or below this carries no sound (-60 dBFS).
SILENT_PEAK = 32
#: From this peak (about -30 dBFS) there was something to hear, not just the
#: noise floor of an idle microphone.
AUDIBLE_PEAK = 1000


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


def is_silent(peak: int) -> bool:
    """Whether a recording with this peak has nothing to hear."""
    return peak <= SILENT_PEAK


def reduction_erased(before_peak: int, after_peak: int) -> bool:
    """Whether noise reduction left nothing of a recording that had sound."""
    return before_peak >= AUDIBLE_PEAK and is_silent(after_peak)
