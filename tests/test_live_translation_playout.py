"""The buffer between Gemini's bursts of translated speech and the speaker."""
import numpy as np
import pytest

from core.live_translation_playout import TranslationPlayout, audible, compress

RATE = 24000
FRAME = RATE // 50


def tone(seconds, level=8000, hertz=200, rate=RATE):
    return (np.sin(2 * np.pi * hertz * np.arange(round(rate * seconds)) / rate) * level).astype("<i2").tobytes()


def quiet(seconds):
    return bytes(round(RATE * seconds) * 2)


def play(buffer, arrivals, seconds):
    """Frames of 20 ms, None where the buffer had nothing, for timed packets."""
    arrivals, frames = list(arrivals), []
    for tick in range(round(seconds * 50)):
        now = tick * 0.02
        while arrivals and arrivals[0][0] <= now:
            buffer.push(arrivals[0][1], now)
            arrivals.pop(0)
        frames.append(buffer.take(FRAME * 2, now))
    return frames


def heard(frames):
    return [frame is not None and bool(audible(np.frombuffer(frame, dtype="<i2"))) for frame in frames]


def gaps(sounding):
    """Runs of silence between the first and the last audible frame."""
    first, last = sounding.index(True), len(sounding) - sounding[::-1].index(True)
    inside = sounding[first:last]
    return sum(1 for before, after in zip(inside, inside[1:]) if before and not after)


def in_packets(pcm, every, packet=0.1):
    size = round(RATE * packet) * 2
    return [((index + 1) * every, pcm[start:start + size])
            for index, start in enumerate(range(0, len(pcm), size))]


def test_speech_starts_with_a_reserve_and_a_short_word_still_plays():
    buffer = TranslationPlayout(RATE)
    buffer.push(tone(0.2), 1.0)
    assert buffer.take(FRAME * 2, 1.1) is None
    buffer.push(tone(0.1), 1.12)
    assert buffer.take(FRAME * 2, 1.12) is not None
    buffer.clear()
    word = tone(0.05)
    buffer.push(word, 2.0)
    assert buffer.take(FRAME * 2, 2.2) is None
    played = b"".join(buffer.take(FRAME * 2, 2.31 + tick * 0.02) for tick in range(3))
    assert len(played) == FRAME * 6 and played[len(word):] == bytes(FRAME * 6 - len(word))
    assert buffer.take(FRAME * 2, 2.4) is None


def test_a_packet_that_comes_a_moment_late_is_not_answered_with_a_new_startup_delay():
    buffer = TranslationPlayout(RATE)
    late = in_packets(tone(3), 0.1)
    late = [(at + (0.4 if at > 1.0 else 0.0), pcm) for at, pcm in late]
    sounding = heard(play(buffer, late, 4))
    assert gaps(sounding) == 1
    first, last = sounding.index(True), len(sounding) - sounding[::-1].index(True)
    # 0.4 s late against a 0.3 s reserve: the gap is the difference and two
    # packets, not a whole new reserve on top.
    assert sounding[first:last].count(False) * 0.02 <= 0.30


def test_an_interpreter_a_little_slower_than_real_time_does_not_chop_its_words():
    phrases = b"".join(tone(2.4) + quiet(0.4) for _ in range(10))
    buffer = TranslationPlayout(RATE)
    sounding = heard(play(buffer, in_packets(phrases, 0.106), 32))
    assert buffer.underruns <= 1
    # The nine pauses between the phrases and at most one gap inside them.
    assert gaps(sounding) <= 10


def test_a_long_burst_after_a_stall_is_heard_whole_and_the_delay_is_worked_off():
    speech = b"".join(tone(1.6) + quiet(0.4) for _ in range(4))
    late = [(0.0, speech)] + [(at, pcm) for at, pcm in in_packets(speech * 10, 0.1)]
    buffer = TranslationPlayout(RATE)
    play(buffer, late, 8)
    behind = buffer.buffered_seconds
    assert behind > 6
    buffer = TranslationPlayout(RATE)
    play(buffer, late, 78)
    assert buffer.dropped_bytes == 0
    assert buffer.buffered_seconds < 2 < behind


def test_a_phrase_delivered_at_once_is_not_hurried_when_the_next_one_is_on_time():
    phrase = tone(2.4) + quiet(0.4)
    buffer = TranslationPlayout(RATE)
    sounding = heard(play(buffer, [(index * 2.8, phrase) for index in range(12)], 34))
    assert buffer.skipped_bytes == 0 and buffer.underruns == 0
    assert gaps(sounding) == 11


def test_only_speech_past_the_limit_is_dropped():
    buffer = TranslationPlayout(RATE, limit_seconds=2)
    buffer.push(tone(3), 0)
    assert buffer.buffered_seconds == 2
    assert buffer.dropped_bytes == RATE * 2


def test_speech_past_the_limit_is_dropped_without_a_click():
    buffer = TranslationPlayout(RATE, limit_seconds=1)
    speech = tone(1)
    # Dropping 7 ms each time lands in another phase of the wave.
    cut = round(RATE * 0.007) * 2
    buffer.push(speech, 0)
    played = [buffer.take(FRAME * 2, 0)]
    for index in range(1, 30):
        missing = RATE * 2 - round(buffer.buffered_seconds * RATE) * 2
        buffer.push((speech * 2)[:missing + cut], index * 0.02)
        played.append(buffer.take(FRAME * 2, index * 0.02))
    assert buffer.dropped_bytes == 29 * cut
    samples = np.frombuffer(b"".join(played), dtype="<i2").astype(int)
    steepest = np.abs(np.diff(np.frombuffer(speech, dtype="<i2").astype(int))).max()
    assert np.abs(np.diff(samples)).max() <= steepest * 1.5


def test_speech_without_pauses_is_compressed_when_the_listener_is_behind():
    buffer = TranslationPlayout(RATE)
    # 5 s late and then on time, with no pause that could be shortened: one
    # pitch period (5 ms) goes from each 80 ms, 1.5 s in 25 s.
    play(buffer, [(0.0, tone(5))] + in_packets(tone(30), 0.1), 30)
    assert buffer.dropped_bytes == 0 and buffer.skipped_bytes > RATE * 2
    assert buffer.buffered_seconds < 4


def test_the_reserve_grows_after_a_gap_and_comes_back_down_when_clean():
    buffer = TranslationPlayout(RATE)
    start = buffer._target
    late = [(at + (0.5 if at > 1.0 else 0.0), pcm) for at, pcm in in_packets(tone(3), 0.1)]
    play(buffer, late, 3)
    assert buffer.underruns == 1 and buffer._target > start
    grown = buffer._target
    buffer.clear()
    assert buffer._target == grown
    play(buffer, in_packets(tone(32), 0.1), 32)
    assert buffer.underruns == 1 and buffer._target == start


@pytest.mark.parametrize("rate", [24000, 48000])
def test_compression_removes_whole_pitch_periods_without_a_click(rate):
    speech = np.frombuffer(tone(0.08, hertz=200, rate=rate), dtype="<i2")
    shorter = compress(speech, rate)
    period = rate // 200
    removed = speech.size - shorter.size
    assert removed > 0 and removed % period == 0
    steepest = np.abs(np.diff(speech.astype(int))).max()
    assert np.abs(np.diff(shorter.astype(int))).max() <= steepest * 1.1
    noise = np.random.default_rng(1).integers(-8000, 8000, speech.size).astype("<i2")
    assert compress(noise, rate) is None


def test_speech_that_runs_dry_is_faded_not_cut():
    buffer = TranslationPlayout(RATE)
    buffer.push(np.full(FRAME, 8000, dtype="<i2").tobytes(), 0)
    frame = np.frombuffer(buffer.take(FRAME * 2, 1.0), dtype="<i2")
    assert frame[0] == 0 and frame[-1] == 0 and frame[FRAME // 2] == 8000
