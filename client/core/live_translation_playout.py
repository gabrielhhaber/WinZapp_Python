"""Playback buffer for Gemini's translated speech, which arrives in bursts.

The interpreter is a stream, not a turn: nothing here waits for a speaker to
finish. The buffer only decides how much translated speech to hold so that a
late packet is not heard, and it changes that amount where nobody hears it, in
the pauses of the translated speech:

- a pause lasts a little longer while the reserve is below its target;
- a pause is shortened, and speech slightly compressed, while the listener is
  behind. Speech is dropped only past ``limit_seconds``.

"Behind" is the least the buffer held over the last seconds, not what it holds
now: a phrase that arrives whole is played out before the next one, and hurrying
through it would only open a gap.

The target starts small and grows when a packet arrives after the reserve ran
dry in the middle of speech, then comes back down while playback stays clean.
"""
import numpy as np

# Both extremes are tested, so -32768 needs no abs() that would overflow int16.
AUDIBLE_PEAK = 250


def audible(samples):
    return samples.max(initial=0) >= AUDIBLE_PEAK or samples.min(initial=0) <= -AUDIBLE_PEAK


def crossfade(ending, starting):
    """``ending`` turning into ``starting``, both int16 and of one length."""
    ramp = np.linspace(0.0, 1.0, ending.size, dtype=np.float32)
    return np.rint(ending * (1.0 - ramp) + starting * ramp).astype("<i2")


def compress(speech, sample_rate):
    """Return ``speech`` one pitch period shorter, or None if it can't be hidden.

    The same idea as Accelerate in WebRTC's NetEQ: find the lag at which the
    signal best repeats itself and cross-fade over it. The pitch is unchanged.
    """
    low, high = sample_rate // 400, sample_rate // 80
    overlap = high
    if speech.size < 2 * high:
        return None
    # A 4-8 kHz copy is enough to find the pitch and keeps the search cheap.
    step = max(1, sample_rate // 8000)
    signal = speech[:(high + overlap) // step * step].astype(np.float32)
    coarse = signal.reshape(-1, step).mean(axis=1)
    window = coarse[:overlap // step]
    lags = np.arange(low // step, high // step + 1)
    shifted = np.stack([coarse[lag:lag + window.size] for lag in lags if lag + window.size <= coarse.size])
    energy = np.sqrt((shifted ** 2).sum(axis=1) * (window ** 2).sum()) + 1.0
    scores = shifted @ window / energy
    best = int(scores.argmax())
    if scores[best] < 0.9:
        return None
    lag = int(lags[best]) * step
    joined = crossfade(speech[:overlap], speech[lag:lag + overlap])
    return np.concatenate((joined, speech[lag + overlap:]))


class TranslationPlayout:
    # Reserve before speech starts, and the bounds it adapts within.
    PREBUFFER_SECONDS = 0.30
    PREBUFFER_STEP_SECONDS = 0.15
    PREBUFFER_MAX_SECONDS = 0.75
    PREBUFFER_DECAY_SECONDS = 30.0
    # With no packet for this long the utterance is over: play what is left.
    TAIL_SECONDS = 0.30
    # Speech that ran dry comes back with this much, not the whole reserve.
    RESUME_SECONDS = 0.16
    # A packet this late after speech ran dry was a gap, not the next phrase.
    UNDERRUN_SECONDS = 1.0
    # Catching up: pauses are cut to KEEP_PAUSE past the first threshold, and
    # speech itself is compressed past the second.
    KEEP_PAUSE_SECONDS = 0.12
    SKIP_PAUSES_SECONDS = 0.40
    COMPRESS_SECONDS = 1.20
    COMPRESS_WINDOW_SECONDS = 0.08
    COMPRESS_EVERY_SECONDS = 0.08
    BEHIND_WINDOW_SECONDS = 4.0
    FADE_SECONDS = 0.005

    def __init__(self, sample_rate, *, limit_seconds=15):
        self._rate = sample_rate
        self._limit = self._bytes(limit_seconds)
        self._target = self._bytes(self.PREBUFFER_SECONDS)
        self._pcm = bytearray()
        self.underruns = 0
        self.dropped_bytes = 0
        self.skipped_bytes = 0
        self.peak_bytes = 0
        self.clear()

    def _bytes(self, seconds):
        return round(self._rate * seconds) * 2

    def clear(self):
        self._pcm.clear()
        self._playing = False
        self._resuming = False
        self._fade_in = True
        self._speaking = False
        self._ran_dry_at = float("-inf")
        self._last_push = 0.0
        self._quiet = 0
        self._clean = 0
        self._since_compress = 0
        self._window = 0
        self._least = self._least_before = 0

    @property
    def buffered_seconds(self):
        return len(self._pcm) / 2 / self._rate

    def push(self, pcm, now):
        if not pcm:
            return
        if not self._playing and now - self._ran_dry_at <= self.UNDERRUN_SECONDS:
            self._ran_dry_at = float("-inf")
            self._resuming = True
            self.underruns += 1
            self._clean = 0
            self._target = min(self._target + self._bytes(self.PREBUFFER_STEP_SECONDS),
                               self._bytes(self.PREBUFFER_MAX_SECONDS))
        self._last_push = now
        self._pcm.extend(pcm)
        self.peak_bytes = max(self.peak_bytes, len(self._pcm))
        excess = len(self._pcm) - self._limit
        if excess > 0:
            # The frame played last goes on into what is dropped, so the
            # speech that comes after must start from there, not from silence.
            fade = self._bytes(self.FADE_SECONDS)
            ending = np.frombuffer(bytes(self._pcm[:fade]), dtype="<i2")
            del self._pcm[:excess]
            starting = np.frombuffer(bytes(self._pcm[:fade]), dtype="<i2")
            self._pcm[:fade] = crossfade(ending, starting).tobytes()
            self.dropped_bytes += excess

    def take(self, size, now):
        """The next ``size`` bytes for the speaker, or None to play nothing."""
        if not self._pcm:
            if self._playing and self._speaking:
                # Not a gap yet: push() decides, by when speech goes on.
                self._ran_dry_at = now
            self._playing = False
            return None
        over = now - self._last_push >= self.TAIL_SECONDS
        if not self._playing:
            needed = self._bytes(self.RESUME_SECONDS) if self._resuming else self._target
            if len(self._pcm) < needed and not over:
                return None
            self._playing, self._resuming = True, False
        self._measure(size)
        if not self._at_pause(size, over):
            return None
        self._compress(size)
        frame = np.frombuffer(bytes(self._pcm[:size]), dtype="<i2").copy()
        del self._pcm[:size]
        heard = audible(frame)
        self._quiet = 0 if heard else self._quiet + size
        self._settle(size)
        if self._fade_in:
            self._fade_in = False
            self._ramp(frame[:round(self._rate * self.FADE_SECONDS)], 0.0, 1.0)
        self._speaking = heard
        if heard and not self._pcm:
            self._ramp(frame[-round(self._rate * self.FADE_SECONDS):], 1.0, 0.0)
            self._fade_in = True
        return frame.tobytes().ljust(size, b"\0")

    def _measure(self, size):
        """Least fill over the last one to two windows: the standing delay."""
        self._least = min(self._least, len(self._pcm))
        self._window += size
        if self._window >= self._bytes(self.BEHIND_WINDOW_SECONDS):
            self._window = 0
            self._least_before, self._least = self._least, len(self._pcm)

    def _behind(self, seconds):
        return min(self._least, self._least_before) > self._target + self._bytes(seconds)

    def _shorten(self, count):
        self._least -= count
        self._least_before -= count
        self.skipped_bytes += count

    def _at_pause(self, size, over):
        """Adjust the reserve where it is not heard. False holds the pause."""
        keep = self._bytes(self.KEEP_PAUSE_SECONDS)
        while len(self._pcm) >= size:
            if audible(np.frombuffer(bytes(self._pcm[:size]), dtype="<i2")):
                return True
            if len(self._pcm) < self._target:
                return over
            if self._quiet < keep or not self._behind(self.SKIP_PAUSES_SECONDS):
                return True
            del self._pcm[:size]
            self._shorten(size)
        return True

    def _compress(self, size):
        window = self._bytes(self.COMPRESS_WINDOW_SECONDS)
        self._since_compress += size
        if (self._since_compress < self._bytes(self.COMPRESS_EVERY_SECONDS)
                or not self._behind(self.COMPRESS_SECONDS)):
            return
        # At most one pitch period per window, so about 5 to 15 percent.
        speech = np.frombuffer(bytes(self._pcm[:window]), dtype="<i2")
        shorter = compress(speech, self._rate) if audible(speech) else None
        if shorter is not None:
            self._since_compress = 0
            self._pcm[:window] = shorter.tobytes()
            self._shorten(window - shorter.size * 2)

    def _settle(self, size):
        self._clean += size
        if self._clean >= self._bytes(self.PREBUFFER_DECAY_SECONDS):
            self._clean = 0
            self._target = max(self._target - self._bytes(self.PREBUFFER_STEP_SECONDS),
                               self._bytes(self.PREBUFFER_SECONDS))

    @staticmethod
    def _ramp(samples, start, end):
        samples[:] = np.rint(samples * np.linspace(start, end, samples.size, dtype=np.float32))
