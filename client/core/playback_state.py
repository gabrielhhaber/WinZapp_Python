"""When a voice message has really finished, and what the status bar says of it.

The 30 ms timer of the panel used to end a voice message only when the
channel's position reached its length. A message played through BASS_FX tempo
can stop a few hundred bytes short of the length (measured at 1.5x), so the
position never got there: the message was over, but the panel kept it loaded
and the status bar went on saying it was playing. BASS knows better: the channel reports
BASS_ACTIVE_STOPPED when it has nothing left to play, whatever its position.
"""


def playback_ended(position, length, stopped: bool) -> bool:
    """Whether a channel that is meant to be playing has nothing left to play:
    BASS says it is stopped, or its position reached a known length."""
    if stopped:
        return True
    return bool(length and length > 0 and position is not None and position >= length)


def playback_status(stream_loaded: bool, is_playing_flag: bool, stopped: bool):
    """The status bar's word for a voice message: "playing", "paused", or None
    when nothing is loaded or the loaded channel has already stopped."""
    if not stream_loaded or stopped:
        return None
    return "playing" if is_playing_flag else "paused"


#: A channel BASS reports as stopped this close to its end may have finished by
#: itself: a message at 1.5x stops a few hundred bytes short (measured), which is
#: under 1% of a normal message but could be over 5% of a clip under a second, so
#: the margin is the larger of a fraction and a fixed number of bytes (about a
#: third of a second of 16-bit audio). Stopped any earlier it was cut off (a
#: stream lost). Within the margin the end signal decides (finish_verdict).
COMPLETED_FRACTION = 0.95
COMPLETED_SLACK_BYTES = 65536


def playback_completed(position, length) -> bool:
    """Close enough to the end by position alone (a necessary, not a sufficient,
    sign: see finish_verdict)."""
    if not (length and length > 0) or position is None:
        return False
    return length - position <= max(length * (1 - COMPLETED_FRACTION), COMPLETED_SLACK_BYTES)


#: How long a channel stopped at its end may wait for BASS's end signal, which
#: is raised on BASS's own thread a moment around the stop.
END_SIGNAL_GRACE_SECONDS = 0.3


def finish_verdict(position, length, signal, waited: float):
    """What a stopped channel's end was: "completed", "cut_off" or "wait".

    signal is the channel's EndSignal (None, or one that could not be
    installed, when BASS offers none: the position decides then). Only the
    signal tells the end from a stop from outside (a device that failed, the
    whole output stopped, an exit): those leave the channel stopped just as
    near its end, so they never count as the end, never mark the message as
    played and never start the next one.
    """
    near_end = playback_completed(position, length)
    if signal is None or not getattr(signal, "installed", False):
        return "completed" if near_end else "cut_off"
    if signal.is_set():
        return "completed"
    if near_end and waited < END_SIGNAL_GRACE_SECONDS:
        return "wait"
    return "cut_off"
