"""A long voice message is encoded at the highest bitrate that fits WhatsApp's
16 MB audio limit (core/voice_size_fit.py), instead of being refused."""

import os
import types
import wave

import main
from core import voice_size_fit
from core.voice_size_fit import (
    MIN_AAC_KBPS, MIN_OPUS_KBPS, VOICE_UPLOAD_LIMIT_BYTES, encode_to_fit,
    fitting_bitrate_kbps, scaled_down_kbps, wav_duration_seconds,
)
from main import MainWindow
from ui.conversations import ConversationsPanel

LIMIT = VOICE_UPLOAD_LIMIT_BYTES


def test_a_short_recording_keeps_the_chosen_bitrate():
    assert fitting_bitrate_kbps(256, 60, MIN_OPUS_KBPS) == 256


def test_a_long_recording_gets_the_highest_bitrate_that_fits():
    # The 2026-12-16 failure: about 16.5 minutes at 256 kbit/s came to 30 MB.
    kbps = fitting_bitrate_kbps(256, 990, MIN_OPUS_KBPS)
    assert kbps < 256
    assert kbps * 1000 / 8 * 990 <= LIMIT
    # Only the 3% safety margin is left unused.
    assert (kbps + 5) * 1000 / 8 * 990 > LIMIT


def test_an_unknown_duration_keeps_the_chosen_bitrate():
    assert fitting_bitrate_kbps(128, None, MIN_OPUS_KBPS) == 128
    assert fitting_bitrate_kbps(128, 0, MIN_OPUS_KBPS) == 128


def test_the_bitrate_never_goes_below_the_minimum():
    assert fitting_bitrate_kbps(256, 10 * 3600, MIN_OPUS_KBPS) == MIN_OPUS_KBPS


def test_an_oversized_encode_is_scaled_down_and_always_lower():
    assert scaled_down_kbps(100, LIMIT * 2, MIN_OPUS_KBPS) < 50
    assert scaled_down_kbps(100, LIMIT + 1, MIN_OPUS_KBPS) == 96
    assert scaled_down_kbps(MIN_OPUS_KBPS, LIMIT * 2, MIN_OPUS_KBPS) is None


def test_wav_duration_is_read_from_the_header(tmp_path):
    path = tmp_path / "v.wav"
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"\0\0" * 16000)
    assert wav_duration_seconds(str(path)) == 2.0
    assert wav_duration_seconds(str(tmp_path / "missing.wav")) is None


def _sized_encoder(tmp_path, bytes_per_kbps, tried):
    def _encode(kbps):
        tried.append(kbps)
        out = tmp_path / f"out{kbps}.ogg"
        out.write_bytes(b"\0" * int(kbps * bytes_per_kbps))
        return str(out)
    return _encode


def test_an_encode_that_fits_is_returned_at_once(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_size_fit, "wav_duration_seconds", lambda _p: 60)
    tried = []
    path = encode_to_fit(_sized_encoder(tmp_path, 10, tried), "v.wav", 128, MIN_OPUS_KBPS)
    assert tried == [128]
    assert path.endswith("out128.ogg")


def test_an_encode_still_over_the_limit_is_redone_lower_and_the_big_file_removed(
        tmp_path, monkeypatch):
    monkeypatch.setattr(voice_size_fit, "wav_duration_seconds", lambda _p: None)
    tried = []
    # The encoder overshoots: 128 kbit/s comes out at 1.5 times the limit.
    per_kbps = LIMIT * 1.5 / 128
    path = encode_to_fit(_sized_encoder(tmp_path, per_kbps, tried), "v.wav", 128,
                         MIN_OPUS_KBPS)
    assert tried[0] == 128 and len(tried) == 2 and tried[1] < 128
    assert not (tmp_path / "out128.ogg").exists()
    assert not (tmp_path / "out128.ogg.oversized").exists()
    assert (tmp_path / f"out{tried[1]}.ogg").stat().st_size <= LIMIT
    assert path.endswith(f"out{tried[1]}.ogg")


def test_a_failed_retry_hands_on_the_first_encode(tmp_path, monkeypatch):
    """Not None: the caller would then send the WAV, larger still."""
    monkeypatch.setattr(voice_size_fit, "wav_duration_seconds", lambda _p: None)
    tried = []

    def _encode(kbps):
        tried.append(kbps)
        if len(tried) > 1:
            return None                       # e.g. ffmpeg timed out
        out = tmp_path / "out.ogg"
        out.write_bytes(b"\0" * (LIMIT + 1))
        return str(out)

    path = encode_to_fit(_encode, "v.wav", 128, MIN_OPUS_KBPS)
    assert len(tried) == 2
    assert path is not None and os.path.getsize(path) == LIMIT + 1


def test_a_failed_encode_is_reported_as_failed(monkeypatch):
    monkeypatch.setattr(voice_size_fit, "wav_duration_seconds", lambda _p: 60)
    assert encode_to_fit(lambda _k: None, "v.wav", 128, MIN_OPUS_KBPS) is None


def test_what_cannot_fit_even_at_the_minimum_is_still_returned(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_size_fit, "wav_duration_seconds", lambda _p: 10 * 3600)
    tried = []
    path = encode_to_fit(_sized_encoder(tmp_path, LIMIT, tried), "v.wav", 128,
                         MIN_OPUS_KBPS)
    assert tried == [MIN_OPUS_KBPS]
    assert path is not None


# ── Wiring: both voice encoders go through it ─────────────────────────────────


class _Encoder:
    _convert_wav_to_ogg = MainWindow._convert_wav_to_ogg
    _encode_wav_to_ogg = MainWindow._encode_wav_to_ogg
    settings = {"general": {"voice_recording_bitrate": 256}}

    def _find_api_ffmpeg(self):
        return __file__  # any existing file stands in for ffmpeg


def test_a_long_mono_voice_message_is_encoded_below_the_chosen_bitrate(
        monkeypatch, tmp_path):
    calls = []

    def _run(args, **_kw):
        calls.append(args)
        open(args[-1], "wb").write(b"ogg")
        return types.SimpleNamespace(returncode=0, stderr=b"")
    monkeypatch.setattr(main.subprocess, "run", _run)
    monkeypatch.setattr(voice_size_fit, "wav_duration_seconds", lambda _p: 990)
    wav = tmp_path / "voz.wav"
    wav.write_bytes(b"RIFF")

    assert _Encoder()._convert_wav_to_ogg(str(wav))

    args = calls[0]
    assert args[args.index("-b:a") + 1] == \
        f"{fitting_bitrate_kbps(256, 990, MIN_OPUS_KBPS)}k"


def test_a_long_stereo_voice_message_is_encoded_below_the_chosen_bitrate(
        monkeypatch, tmp_path):
    from core import audio_transcode
    m4a = tmp_path / "out.m4a"
    m4a.write_bytes(b"M4A")
    seen = []

    def _encode(ffmpeg, wav, bitrate="192k"):
        seen.append(bitrate)
        return str(m4a)
    monkeypatch.setattr(audio_transcode, "encode_system_audio_to_m4a", _encode)
    monkeypatch.setattr(voice_size_fit, "wav_duration_seconds", lambda _p: 1500)
    panel = types.SimpleNamespace(main_window=types.SimpleNamespace(
        _find_api_ffmpeg=lambda: "ff",
        settings={"general": {"voice_recording_bitrate_stereo": 256}}))

    assert ConversationsPanel._encode_stereo_voice(panel, "v.wav") == b"M4A"

    assert seen == [f"{fitting_bitrate_kbps(256, 1500, MIN_AAC_KBPS)}k"]
