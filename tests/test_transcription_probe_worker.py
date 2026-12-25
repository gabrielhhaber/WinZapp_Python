"""The hardware probe runs apart, so CUDA never stays in WinZapp (#1386)."""

import json
import os
import subprocess

import pytest

from core.transcription import device, probe_worker, temp_sweep

_CARD = device.HardwareProbe(
    cuda_available=True, cuda_device_count=1, compute_capability=(8, 6),
    total_vram_mb=4096, free_vram_mb=3900, total_ram_mb=16000,
    available_ram_mb=8000, cuda_libraries_ok=True,
    cpu_compute_types=("int8",), cuda_compute_types=("float16", "int8"),
)


class _Child:
    """subprocess.run's stand-in: runs the worker's main() on the given env."""

    def __init__(self):
        self.command = None
        self.out = ""

    def __call__(self, command, env=None, **kwargs):
        self.command = command
        self.out = json.loads(env[probe_worker.ENV_REQUEST])["out"]
        assert kwargs["check"] and kwargs["timeout"] == probe_worker.TIMEOUT_SECONDS
        code = probe_worker.main(env)
        if code:
            raise subprocess.CalledProcessError(code, command)


def test_the_answer_comes_back_whole_and_its_file_is_removed(monkeypatch):
    monkeypatch.setattr(device, "measure_hardware", lambda: _CARD)
    child = _Child()

    assert probe_worker.probe(run=child) == _CARD
    assert child.command[-1] == probe_worker.WORKER_FLAG
    assert not os.path.exists(child.out)


def test_the_child_is_told_the_cuda_folders(monkeypatch, tmp_path):
    registered = []
    monkeypatch.setattr(device, "cuda_library_directories", lambda: (str(tmp_path),))
    monkeypatch.setattr(device, "register_cuda_library_directory", registered.append)
    monkeypatch.setattr(device, "measure_hardware", device.HardwareProbe)

    probe_worker.probe(run=_Child())

    assert registered == [str(tmp_path)]


def test_a_child_that_fails_is_measured_here(monkeypatch):
    monkeypatch.setattr(device, "measure_hardware", lambda: _CARD)

    def _cannot_start(*_args, **_kwargs):
        raise OSError("blocked")

    assert probe_worker.probe(run=_cannot_start) == _CARD


def test_a_child_that_hangs_is_not_repeated_here(monkeypatch):
    monkeypatch.setattr(device, "measure_hardware",
                        lambda: pytest.fail("measured in WinZapp's own process"))

    def _hangs(command, **_kwargs):
        raise subprocess.TimeoutExpired(command, probe_worker.TIMEOUT_SECONDS)

    answer = probe_worker.probe(run=_hangs)

    assert not device.cuda_usable(answer)
    assert answer.cuda_probe_error


def test_on_windows_nothing_is_measured_in_this_process(monkeypatch):
    monkeypatch.setattr(device.sys, "platform", "win32")
    monkeypatch.setattr(probe_worker, "probe", lambda: _CARD)
    monkeypatch.setattr(device, "measure_hardware",
                        lambda: pytest.fail("measured in WinZapp's own process"))

    assert device.probe_hardware() == _CARD


def test_main_py_really_answers_as_the_worker(monkeypatch):
    """The real command: main.py hands over before building anything."""
    monkeypatch.setattr(device, "measure_hardware",
                        lambda: pytest.fail("the child did not answer"))

    answer = probe_worker.probe()

    assert answer.total_ram_mb


def test_a_frozen_build_is_its_own_worker():
    assert probe_worker.worker_command("WinZapp.exe", frozen=True) == [
        "WinZapp.exe", probe_worker.WORKER_FLAG]


def test_a_killed_run_leaves_nothing_the_sweep_misses():
    assert probe_worker.TEMP_PREFIX in temp_sweep.PREFIXES
