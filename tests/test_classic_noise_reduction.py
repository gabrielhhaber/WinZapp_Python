import numpy as np
import pytest

from core import classic_noise_reduction as classic
from core.voice_nr_options import CLASSIC_ENGINES, NR_ENGINES, voice_nr_engine


def _noisy_pcm(rate, channels, seconds=1.0):
    rng = np.random.default_rng(7)
    t = np.arange(int(rate * seconds)) / rate
    mono = np.sin(2 * np.pi * 220 * t) * 5000 + rng.normal(0, 1200, t.size)
    return np.stack([mono] * channels, axis=1).astype("<i2").tobytes()


def test_the_engine_list_keeps_the_old_choices_and_adds_the_two_levels():
    assert set(NR_ENGINES) == {"neural", "speex", "webrtc", "basic"}
    assert CLASSIC_ENGINES == ("speex", "webrtc")


@pytest.mark.parametrize("engine", ["speex", "webrtc"])
def test_a_classic_engine_chosen_in_the_window_is_the_engine(engine):
    settings = {"general": {"voice_nr_engine": engine, "noise_reduction_neural": False}}
    assert voice_nr_engine(settings) == engine


def test_the_neural_flag_still_wins_when_it_is_on():
    settings = {"general": {"voice_nr_engine": "speex", "noise_reduction_neural": True}}
    assert voice_nr_engine(settings) == "neural"


def test_the_default_stays_neural():
    assert voice_nr_engine({"general": {}}) == "neural"


@pytest.mark.parametrize("rate,channels", [(48000, 1), (44100, 2)])
def test_webrtc_keeps_the_length_and_layout(rate, channels):
    pytest.importorskip("livekit")
    audio = _noisy_pcm(rate, channels)
    cleaned = classic.reduce_classic_noise(audio, rate, channels, "webrtc")
    assert len(cleaned) == len(audio)
    assert cleaned != audio


@pytest.mark.parametrize("rate,channels", [(48000, 1), (44100, 2)])
def test_speex_keeps_the_length_and_layout(rate, channels):
    if not classic.speex_available():
        pytest.skip("libspeexdsp is not installed here")
    audio = _noisy_pcm(rate, channels)
    cleaned = classic.reduce_classic_noise(audio, rate, channels, "speex")
    assert len(cleaned) == len(audio)


def test_an_unknown_engine_is_refused():
    with pytest.raises(ValueError):
        classic.reduce_classic_noise(b"\0\0" * 480, 48000, 1, "gate")


def test_a_missing_speex_library_raises_so_the_caller_can_fall_back(monkeypatch):
    monkeypatch.setattr(classic, "_speex_lib", None)
    monkeypatch.setattr(classic, "_library_candidates", lambda: ["no-such-speexdsp-library"])
    with pytest.raises(RuntimeError):
        classic.reduce_classic_noise(_noisy_pcm(48000, 1), 48000, 1, "speex")
