"""What the automatic queue does over a whole batch of audio, not one at a time.

Two options of Settings > Local transcription, both off unless ticked: keep the
model loaded while the queue has more to do, and say how the queue is going.
"""

import time

SETTING_HOLD_MODEL = "auto_hold_model"
SETTING_ANNOUNCE = "auto_announce_queue"

#: Fewer than this is not a batch: a note or two arriving says nothing.
MIN_BATCH = 3
PROGRESS_SECONDS = 300.0
#: A held model is let go this often, so the busy-card check can measure the
#: card without it: a game may have been opened since.
RECHECK_SECONDS = 600.0

START = "transcription_batch_started"
PROGRESS = "transcription_batch_progress"
DONE = "transcription_batch_done"


class Batch:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._held_since = None
        self._said_at = None  # None: no batch being announced
        self._done = 0

    def hold(self, residency, waiting: int) -> None:
        """Before a run: `waiting` counts it and those behind it."""
        now = self._clock()
        if self._held_since is not None and now - self._held_since >= RECHECK_SECONDS:
            self.release(residency)
        if self._held_since is None and waiting > 1:
            residency.hold()
            self._held_since = now

    def release(self, residency) -> None:
        if self._held_since is not None:
            self._held_since = None
            residency.let_go()

    def starting(self, waiting: int):
        """(i18n key, count) to say before the first run, or None."""
        if self._said_at is not None or waiting < MIN_BATCH:
            return None
        self._said_at, self._done = self._clock(), 0
        return START, waiting

    def finished_one(self, waiting: int):
        """(i18n key, count) to say after a message was dealt with, or None.
        Said here and not before a run: while the queue waits for a busy card
        it tries again every minute, and nothing progresses."""
        if self._said_at is None:
            return None
        self._done += 1
        now = self._clock()
        if waiting and now - self._said_at >= PROGRESS_SECONDS:
            self._said_at = now
            return PROGRESS, waiting
        return None

    def idle(self, waiting: int):
        """(i18n key, count) once the batch is over. One put off (a busy card,
        a pause) is not over."""
        if self._said_at is None or waiting:
            return None
        self._said_at = None
        return DONE, self._done
