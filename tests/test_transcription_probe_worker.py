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


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(probe_worker, "_last", None)
    monkeypatch.setattr(probe_worker, "_closing", False)
    monkeypatch.setattr(probe_worker, "_children", set())


class _Watchdog:
    def __init__(self):
        self.calls = []

    def dump_traceback_later(self, seconds, exit=False, file=None):
        self.calls.append(("armed", seconds, exit))

    def cancel_dump_traceback_later(self):
        self.calls.append("cancelled")


class _Child:
    """subprocess.Popen's stand-in: its wait() runs the worker's main()."""

    def __init__(self, exit_code=None, hangs=False):
        self.launches = 0
        self.command = None
        self.out = ""
        self.killed = False
        self._exit_code, self._hangs = exit_code, hangs

    def __call__(self, command, env=None, **_kwargs):
        self.launches += 1
        self.command, self._env = command, env
        self.out = json.loads(env[probe_worker.ENV_REQUEST])["out"]
        return self

    def wait(self, timeout=None):
        if self.killed:
            return 1
        if self._hangs:
            raise subprocess.TimeoutExpired(self.command, timeout)
        if self._exit_code is not None:
            return self._exit_code
        return probe_worker.main(self._env, watchdog=_Watchdog())

    def kill(self):
        self.killed = True


def _not_here():
    pytest.fail("measured in WinZapp's own process")


def test_the_answer_comes_back_whole_and_its_file_is_removed(monkeypatch):
    monkeypatch.setattr(device, "measure_hardware", lambda: _CARD)
    child = _Child()

    assert probe_worker.probe(popen=child) == _CARD
    assert child.command[-1] == probe_worker.WORKER_FLAG
    assert not os.path.exists(child.out)
    assert not probe_worker._children


def test_probes_in_a_row_share_one_child_until_it_is_old(monkeypatch):
    monkeypatch.setattr(device, "measure_hardware", lambda: _CARD)
    child, now = _Child(), [0.0]

    for _ in range(3):
        probe_worker.probe(popen=child, clock=lambda: now[0])
    assert child.launches == 1

    now[0] = probe_worker.REUSE_SECONDS
    probe_worker.probe(popen=child, clock=lambda: now[0])
    assert child.launches == 2


@pytest.mark.parametrize("card, launches", [(_CARD, 3), (
    device.HardwareProbe(total_ram_mb=16000, available_ram_mb=8000), 1)])
def test_a_fresh_probe_measures_again_only_where_there_is_a_card(monkeypatch, card, launches):
    monkeypatch.setattr(device, "measure_hardware", lambda: card)
    child = _Child()
    for _ in range(3):
        assert probe_worker.probe(popen=child, clock=lambda: 0.0, fresh=True) == card
    assert child.launches == launches


def test_changed_cuda_libraries_drop_the_answer(monkeypatch):
    monkeypatch.setattr(device, "measure_hardware", lambda: _CARD)
    child = _Child()
    probe_worker.probe(popen=child)

    device.forget_cuda_library_answer()
    probe_worker.probe(popen=child)

    assert child.launches == 2


def test_the_child_is_told_the_cuda_folders(monkeypatch, tmp_path):
    registered = []
    monkeypatch.setattr(device, "cuda_library_directories", lambda: (str(tmp_path),))
    monkeypatch.setattr(device, "register_cuda_library_directory", registered.append)
    monkeypatch.setattr(device, "measure_hardware", device.HardwareProbe)

    probe_worker.probe(popen=_Child())

    assert registered == [str(tmp_path)]


def test_a_child_that_cannot_start_is_measured_here(monkeypatch):
    monkeypatch.setattr(device, "measure_hardware", lambda: _CARD)

    def _cannot_start(*_args, **_kwargs):
        raise OSError("blocked")

    assert probe_worker.probe(popen=_cannot_start) == _CARD


@pytest.mark.parametrize("failure", [{"hangs": True}, {"exit_code": 3}])
def test_a_child_that_hangs_or_dies_is_not_repeated_here(monkeypatch, failure):
    monkeypatch.setattr(device, "measure_hardware", _not_here)

    answer = probe_worker.probe(popen=_Child(**failure))

    assert not device.cuda_usable(answer)
    assert device.resolve_device("auto", answer)[1] == device.REASON_CUDA_DRIVER_ERROR
    assert probe_worker._last is None


def test_closing_kills_the_running_child_and_starts_no_more(monkeypatch):
    monkeypatch.setattr(device, "measure_hardware", _not_here)
    running = _Child()
    probe_worker._children.add(running)

    probe_worker.stop_for_exit()
    late = _Child()
    probe_worker.probe(popen=late)

    assert running.killed
    assert late.launches == 0


def test_the_child_ends_itself_if_the_driver_hangs(monkeypatch, tmp_path):
    monkeypatch.setattr(device, "measure_hardware", device.HardwareProbe)
    request = json.dumps({"out": str(tmp_path / "answer.json")})
    watchdog = _Watchdog()

    probe_worker.main({probe_worker.ENV_REQUEST: request}, watchdog=watchdog)

    assert watchdog.calls == [("armed", probe_worker.TIMEOUT_SECONDS, True), "cancelled"]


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

    assert answer.total_ram_mb and not answer.cuda_probe_error


def test_a_frozen_build_is_its_own_worker():
    assert probe_worker.worker_command("WinZapp.exe", frozen=True) == [
        "WinZapp.exe", probe_worker.WORKER_FLAG]


def test_a_killed_run_leaves_nothing_the_sweep_misses():
    assert probe_worker.TEMP_PREFIX in temp_sweep.PREFIXES
