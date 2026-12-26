"""A silent voice message never leaves unnoticed (core/voice_level.py)."""

from array import array

import pytest

from core.audio_devices import describe_input_device
from core.voice_level import (
    AUDIBLE, AUDIBLE_PEAK, ERASED, SILENT, SILENT_PEAK, as_recorded,
    level_verdict, pcm_peak)


def _pcm(*values):
    return array("h", values).tobytes()


@pytest.mark.parametrize("chunks,peak", [
    ([], 0),
    ([b""], 0),
    ([_pcm(0, 0, 0)], 0),
    ([_pcm(500, 500, 500)], 0),                 # a dead input at a DC offset
    ([_pcm(-2000, 2000)], 2000),
    ([_pcm(0, 0), _pcm(-32768, 32767)], 32768),
    ([_pcm(1, -1) + b"\x01"], 1),                # an odd trailing byte
])
def test_pcm_peak(chunks, peak):
    assert pcm_peak(chunks) == peak


@pytest.mark.parametrize("recorded,final,verdict", [
    (20000, 18000, AUDIBLE),
    (0, 0, SILENT),
    (SILENT_PEAK, SILENT_PEAK, SILENT),
    (AUDIBLE_PEAK - 1, 0, SILENT),   # only room noise: nothing to bring back
    (AUDIBLE_PEAK, 0, ERASED),
    (20000, SILENT_PEAK + 1, AUDIBLE),
])
def test_level_verdict(recorded, final, verdict):
    assert level_verdict(recorded, final) == verdict


def test_as_recorded_keeps_the_channel_choice_of_the_send():
    left_only = [_pcm(3000, 0, -3000, 0) * 40]
    assert as_recorded(left_only, 2, "auto", True) == (_pcm(3000, -3000) * 40, 1)
    assert as_recorded(left_only, 2, "stereo", True) == (left_only[0], 2)
    assert as_recorded(left_only, 2, "mono", False) == (_pcm(1500, -1500) * 40, 1)


class _PyAudio:
    def get_default_input_device_info(self):
        return {"name": "Microfone", "hostApi": 0}

    def get_device_info_by_index(self, index):
        return {"name": "Headset", "hostApi": 1}

    def get_host_api_info_by_index(self, index):
        return {"name": ("MME", "Windows WASAPI")[index]}


def test_describe_input_device():
    assert describe_input_device(_PyAudio(), None) == "default device 'Microfone' (MME)"
    assert describe_input_device(_PyAudio(), 7) == "device 7 'Headset' (Windows WASAPI)"
    assert "not described" in describe_input_device(object(), None)
