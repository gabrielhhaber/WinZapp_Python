"""A silent voice message never leaves unnoticed (core/voice_level.py)."""

from array import array

import pytest

from core.audio_devices import describe_input_device
from core.voice_level import (
    AUDIBLE_PEAK, SILENT_PEAK, is_silent, pcm_peak, reduction_erased)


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


@pytest.mark.parametrize("peak,silent", [
    (0, True), (SILENT_PEAK, True), (SILENT_PEAK + 1, False),
])
def test_is_silent(peak, silent):
    assert is_silent(peak) is silent


@pytest.mark.parametrize("before,after,erased", [
    (20000, 18000, False),
    (AUDIBLE_PEAK - 1, 0, False),   # only room noise: nothing was lost
    (AUDIBLE_PEAK, 0, True),
    (20000, SILENT_PEAK + 1, False),
])
def test_reduction_erased(before, after, erased):
    assert reduction_erased(before, after) is erased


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
