"""Neural noise reduction on the outgoing call microphone.

The model is never loaded: a fake stands in for DPDFNet, with the property that
matters to the streaming plumbing -- it answers four hops late and otherwise
hands the spectrum back unchanged -- so what comes out must be the input, 60 ms
later, whatever the chunking.
"""

from collections import deque
from types import SimpleNamespace as N

import logging

import numpy as np
import pytest

from core import call_audio, call_neural_denoise as cnd
from core import neural_noise_reduction as nn
from core.call_audio import CallAudioConfig, CallAudioSession

RATE = cnd.SAMPLE_RATE


class _Session:
    """Answers each frame with the one from MODEL_DELAY / HOP hops earlier."""

    def __init__(self, bad=None, gain=1.0):
        self.gain = gain
        self.frames = deque([np.zeros((1, 1, 481, 2), np.float32)] * (nn.MODEL_DELAY // nn.HOP))
        self.bad = bad
        self.calls = 0

    def run(self, _names, feeds):
        self.calls += 1
        frame = next(v for v in feeds.values() if v.shape == (1, 1, 481, 2))
        state = next(v for v in feeds.values() if v.shape != (1, 1, 481, 2))
        self.frames.append(frame.copy())
        out = self.frames.popleft()
        if self.bad is not None:
            out = np.full_like(out, self.bad)
        return [out * self.gain, state]


def _fake_denoiser(session=None):
    session = session or _Session()
    # Input names are matched by shape in the fake; any distinct names do.
    return N(_session=session, _names=("spec", "state", "spec_out", "state_out"),
             _initial_state=np.zeros(4, np.float32)), session


def _signal(seconds=1.0, seed=1):
    return (np.random.default_rng(seed).uniform(-0.5, 0.5, int(RATE * seconds))
            .astype(np.float32))


def _run(denoiser, signal, sizes):
    out, pos = [], 0
    for size in sizes * (len(signal) // sum(sizes) + 1):
        if pos >= len(signal):
            break
        out.append(denoiser.process(signal[pos:pos + size]))
        pos += size
    return np.concatenate(out)


def test_the_latency_is_the_window_plus_the_model_delay():
    assert cnd.LATENCY_SAMPLES == nn.WINDOW + nn.MODEL_DELAY == 2880
    assert cnd.SAMPLE_RATE == 48000


def test_output_is_the_input_delayed_by_the_latency_and_as_long():
    model, _ = _fake_denoiser()
    denoiser = cnd.CallNeuralDenoiser(loader=lambda: model)
    signal = _signal()
    # whole 10 ms frames, as the call delivers them
    out = _run(denoiser, signal, [480])
    assert out.size == signal.size
    assert np.all(out[:cnd.LATENCY_SAMPLES] == 0)
    assert np.allclose(out[cnd.LATENCY_SAMPLES:], signal[:-cnd.LATENCY_SAMPLES], atol=1e-4)


def test_chunking_does_not_change_the_result():
    signal = _signal(0.6)
    reference = _run(cnd.CallNeuralDenoiser(loader=lambda: _fake_denoiser()[0]), signal, [480])
    for sizes in ([1], [137, 480, 959], [960], [333, 7]):
        out = _run(cnd.CallNeuralDenoiser(loader=lambda: _fake_denoiser()[0]), signal, sizes)
        assert out.size == signal.size
        assert np.allclose(out, reference, atol=1e-4), sizes


def test_the_model_loads_on_the_first_frame_not_at_construction():
    loads = []

    def loader():
        loads.append(1)
        return _fake_denoiser()[0]

    denoiser = cnd.CallNeuralDenoiser(loader=loader)
    assert loads == []
    denoiser.process(np.zeros(480, np.float32))
    denoiser.process(np.zeros(480, np.float32))
    assert loads == [1]


def test_an_empty_chunk_is_returned_empty_and_loads_nothing():
    loads = []
    denoiser = cnd.CallNeuralDenoiser(loader=lambda: loads.append(1))
    assert denoiser.process(np.empty(0, np.float32)).size == 0
    assert loads == []


def test_non_finite_output_raises_so_the_caller_can_drop_the_stage():
    model, _ = _fake_denoiser(_Session(bad=np.nan))
    denoiser = cnd.CallNeuralDenoiser(loader=lambda: model)
    with pytest.raises(ValueError):
        _run(denoiser, _signal(0.5), [480])


class _Clock:
    """Each call advances by `step`: the stage thinks every run took that long."""

    def __init__(self, step):
        self.now, self.step = 0.0, step

    def __call__(self):
        self.now += self.step
        return self.now


def _load_for(step_per_call, seconds):
    model, _ = _fake_denoiser()
    # process() reads the clock twice per chunk: the difference is `step`
    clock = _Clock(step_per_call)
    denoiser = cnd.CallNeuralDenoiser(loader=lambda: model, clock=clock)
    _run(denoiser, _signal(seconds), [480])
    return denoiser


def test_a_model_that_keeps_up_is_never_dropped():
    denoiser = _load_for(0.002, 6.0)   # 2 ms for every 10 ms: load 0.2
    assert not denoiser.too_slow
    assert denoiser.load == pytest.approx(0.2, abs=0.05)


def test_a_model_that_cannot_keep_up_is_dropped_after_two_slow_checks():
    one_check = _load_for(0.009, cnd.CHECK_SECONDS + 0.1)   # load 0.9, one check only
    assert not one_check.too_slow
    sustained = _load_for(0.009, 2 * cnd.CHECK_SECONDS + 0.2)
    assert sustained.too_slow
    assert sustained.diagnostics()["state"] == cnd.STATE_TOO_SLOW


def test_one_slow_check_between_fast_ones_does_not_count():
    model, _ = _fake_denoiser()
    steps = iter([0.002] * 205 + [0.009] * 205 + [0.002] * 400)

    class Varying:
        now = 0.0
        toggle = False

        def __call__(self):
            self.toggle = not self.toggle
            if self.toggle:
                self.step = next(steps, 0.002)
            else:
                self.now += self.step
            return self.now

    denoiser = cnd.CallNeuralDenoiser(loader=lambda: model, clock=Varying())
    _run(denoiser, _signal(8.0), [480])
    assert not denoiser.too_slow


def test_diagnostics_report_latency_and_engine():
    info = cnd.CallNeuralDenoiser(loader=lambda: _fake_denoiser()[0]).diagnostics()
    assert info["latency_ms"] == 60 and info["engine"] == "dpdfnet2"


# ---- wiring in the call audio session ---------------------------------------

class _Processor:
    built = []

    def __init__(self, *, echo_cancellation, noise_suppression):
        self.echo, self.noise = echo_cancellation, noise_suppression
        self.delays = []
        _Processor.built.append(self)

    def set_stream_delay_ms(self, ms):
        self.delays.append(ms)

    def diagnostics(self):
        return {"echo": self.echo, "noise": self.noise}


@pytest.fixture
def session_for(monkeypatch):
    _Processor.built = []
    monkeypatch.setattr(call_audio, "CallAudioProcessor", _Processor)

    def make(*, echo=True, noise=False, neural=False, model=True):
        monkeypatch.setattr(call_audio, "neural_noise_available", lambda: model)
        session = CallAudioSession(
            N(), CallAudioConfig("test", echo_cancellation=echo, noise_suppression=noise,
                                 neural_noise_suppression=neural))
        session._restart_echo_reference()
        return session

    return make


def test_neural_replaces_webrtcs_suppressor_when_the_model_is_there(session_for):
    session = session_for(noise=True, neural=True)
    assert isinstance(session._neural_denoiser, cnd.CallNeuralDenoiser)
    assert session._processor.echo is True and session._processor.noise is False


def test_neural_alone_keeps_the_echo_canceller_without_the_suppressor(session_for):
    session = session_for(neural=True)
    assert session._neural_denoiser is not None
    assert session._processor.noise is False


def test_neural_with_echo_off_needs_no_processor_at_all(session_for):
    session = session_for(echo=False, neural=True)
    assert session._neural_denoiser is not None and session._processor is None


def test_without_the_model_the_option_falls_back_to_webrtcs_suppressor(session_for):
    session = session_for(neural=True, model=False)
    assert session._neural_denoiser is None
    assert session._processor.noise is True


def test_the_plain_option_does_not_need_the_model_or_start_the_neural_stage(session_for):
    session = session_for(noise=True, model=False)
    assert session._neural_denoiser is None and session._processor.noise is True
    session = session_for(noise=True, model=True)
    assert session._neural_denoiser is None and session._processor.noise is True


def test_both_off_builds_only_the_echo_canceller(session_for):
    session = session_for()
    assert session._neural_denoiser is None and session._processor.noise is False


class _Neural:
    def __init__(self, *, raises=False, slow=False):
        self.raises, self.too_slow = raises, slow

    def process(self, samples):
        if self.raises:
            raise RuntimeError("model failed")
        return samples * 0.5

    def diagnostics(self):
        return {}


def _pcm(value=0.5, n=480):
    return (np.full(n, value) * 32767).astype("<i2").tobytes()


def test_a_failing_stage_is_dropped_and_webrtcs_suppressor_takes_over(session_for):
    session = session_for(echo=True, neural=True)
    stage = _Neural(raises=True)
    session._neural_denoiser = stage
    pcm = _pcm()
    assert session._denoise_microphone(stage, pcm) == pcm   # this frame goes out as it was
    assert session._neural_denoiser is None
    assert session._processor.noise is True and session._processor.echo is True


def test_a_stage_that_cannot_keep_up_hands_over_after_the_frame(session_for):
    session = session_for(echo=True, neural=True)
    stage = _Neural(slow=True)
    session._neural_denoiser = stage
    cleaned = session._denoise_microphone(stage, _pcm(0.5))
    samples = np.frombuffer(cleaned, "<i2") / 32768.0
    assert np.allclose(samples, 0.25, atol=1e-3)            # this frame was still cleaned
    assert session._neural_denoiser is None and session._processor.noise is True


def test_a_healthy_stage_stays(session_for):
    session = session_for(neural=True)
    stage = _Neural()
    session._neural_denoiser = stage
    session._denoise_microphone(stage, _pcm())
    assert session._neural_denoiser is stage


def test_stopping_the_session_drops_the_stage(session_for):
    session = session_for(neural=True)
    assert session._neural_denoiser is not None
    session.stop(notify_bridge=False)
    assert session._neural_denoiser is None and session._processor is None


def test_a_fallback_racing_with_stop_does_not_bring_the_processor_back(session_for):
    session = session_for(echo=True, neural=True)
    stage = _Neural(raises=True)
    session._neural_denoiser = stage
    session._processor = None
    session._stop_event.set()
    session._denoise_microphone(stage, _pcm())
    assert session._neural_denoiser is None and session._processor is None


# ---- levels for the debug log -------------------------------------------------

def _noisy_pauses(seconds=3.0, seed=2):
    """Quiet noise with loud bursts, so the floor is the noise and not the speech."""
    rng = np.random.default_rng(seed)
    n = int(RATE * seconds)
    out = rng.normal(0, 0.01, n).astype(np.float32)
    for start in range(0, n - 4800, 24000):          # a burst every half second
        out[start:start + 4800] += rng.normal(0, 0.2, 4800).astype(np.float32)
    return np.clip(out, -1, 1)


def test_nothing_is_measured_unless_the_log_is_at_debug():
    model, _ = _fake_denoiser()
    denoiser = cnd.CallNeuralDenoiser(loader=lambda: model)
    _run(denoiser, _noisy_pauses(), [480])
    assert denoiser.levels() is None


def test_levels_show_how_much_quieter_the_pauses_come_out(caplog):
    caplog.set_level(logging.DEBUG)
    model, _ = _fake_denoiser(_Session(gain=0.1))     # the model takes 20 dB off everything
    denoiser = cnd.CallNeuralDenoiser(loader=lambda: model)
    _run(denoiser, _noisy_pauses(), [480])

    levels = denoiser.levels()

    assert levels["chunks"] > 250
    assert levels["floor_drop_db"] == pytest.approx(20.0, abs=1.0)
    assert levels["in_dbfs"] - levels["out_dbfs"] == pytest.approx(20.0, abs=1.0)
    assert levels["floor_in_dbfs"] < levels["in_dbfs"]    # the floor is the quiet part


def test_a_model_that_changes_nothing_reports_no_drop(caplog):
    caplog.set_level(logging.DEBUG)
    model, _ = _fake_denoiser()
    denoiser = cnd.CallNeuralDenoiser(loader=lambda: model)
    _run(denoiser, _noisy_pauses(), [480])
    assert denoiser.levels()["floor_drop_db"] == pytest.approx(0.0, abs=0.5)


def test_reading_the_levels_starts_a_new_window(caplog):
    caplog.set_level(logging.DEBUG)
    model, _ = _fake_denoiser()
    denoiser = cnd.CallNeuralDenoiser(loader=lambda: model)
    _run(denoiser, _noisy_pauses(), [480])
    assert denoiser.levels() is not None
    assert denoiser.levels() is None


def test_the_priming_silence_is_not_measured(caplog):
    caplog.set_level(logging.DEBUG)
    model, _ = _fake_denoiser()
    denoiser = cnd.CallNeuralDenoiser(loader=lambda: model)
    denoiser.process(np.full(cnd.LATENCY_SAMPLES, 0.1, np.float32))   # all of it is priming
    assert denoiser.levels() is None


def test_the_levels_line_is_written_at_debug_only(caplog):
    class Stage:
        def diagnostics(self):
            return {"state": "ready"}

        def levels(self):
            return {"floor_drop_db": 12.0}

    caplog.set_level(logging.INFO)
    CallAudioSession._log_neural_diagnostics(Stage())
    assert "neural noise reduction" in caplog.text and "neural noise levels" not in caplog.text

    caplog.clear()
    caplog.set_level(logging.DEBUG)
    CallAudioSession._log_neural_diagnostics(Stage())
    assert "neural noise levels" in caplog.text and "12.0" in caplog.text


def test_the_default_clock_is_the_threads_cpu_time_not_wall_clock():
    # Issue 1233: a descheduled sender thread must not look like a slow model.
    import time
    assert cnd.CallNeuralDenoiser(loader=lambda: None)._clock is time.thread_time
