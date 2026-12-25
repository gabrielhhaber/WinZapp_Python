"""The hardware probe in a process of its own (issue #1386).

Counting CUDA devices initialises the NVIDIA driver, and it stays initialised
until the process that did it ends: probed inside WinZapp, one transcription
kept a laptop's card powered, with its fans running, until WinZapp was closed.
So on Windows `probe()` starts WinZapp's own program with WORKER_FLAG (main.py
hands that over before importing anything else); that process measures,
writes the figures to a temporary file and exits, and the card goes back to
sleep.

The answer goes through a file because a windowed build may have no stdout.
It holds figures about the machine only.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import subprocess
import sys
import tempfile

from core.transcription import device, errors

#: The argument that makes WinZapp's executable this process.
WORKER_FLAG = "--hardware-probe-worker"
#: JSON handed over in the environment: the answer file and the CUDA folders.
ENV_REQUEST = "WINZAPP_HARDWARE_PROBE"
#: The answer file's name; listed in temp_sweep.PREFIXES.
TEMP_PREFIX = "winzapp-hwprobe-"
#: A healthy probe takes a few seconds; past this the driver is stuck.
TIMEOUT_SECONDS = 60

_TUPLE_FIELDS = ("compute_capability", "missing_cuda_libraries",
                 "cpu_compute_types", "cuda_compute_types")


def worker_command(executable=None, frozen=None, client_dir=None) -> list:
    """WinZapp's own program with the worker flag."""
    executable = executable or sys.executable
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if frozen:
        return [executable, WORKER_FLAG]
    client_dir = client_dir or os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    return [executable, os.path.join(client_dir, "main.py"), WORKER_FLAG]


def decode(data) -> device.HardwareProbe:
    """The HardwareProbe of the worker's JSON, which turned tuples into lists."""
    values = dict(data)
    for name in _TUPLE_FIELDS:
        if values.get(name) is not None:
            values[name] = tuple(values[name])
    return device.HardwareProbe(**values)


def probe(run=subprocess.run) -> device.HardwareProbe:
    """Measure in a child process. Never raises.

    A child that cannot be started or gives no usable answer is measured here
    instead: the card then stays awake, which is better than transcribing on
    the processor without saying why. A child that hangs is not repeated here,
    where it would hang WinZapp's own thread for ever.
    """
    path = ""
    try:
        handle, path = tempfile.mkstemp(prefix=TEMP_PREFIX, suffix=".json")
        os.close(handle)
        env = dict(os.environ)
        env[ENV_REQUEST] = json.dumps(
            {"out": path, "libraries": list(device.cuda_library_directories())})
        run(worker_command(), env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=TIMEOUT_SECONDS, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        with open(path, encoding="utf-8") as answer_file:
            answer = decode(json.load(answer_file))
        logging.info("[transcription] hardware probe: %s", answer)
        return answer
    except subprocess.TimeoutExpired:
        logging.warning("[transcription] the hardware probe process did not answer in %ss",
                        TIMEOUT_SECONDS)
        total, available, _error = device._probe_ram_mb()
        return device.HardwareProbe(
            total_ram_mb=total, available_ram_mb=available,
            cuda_probe_error="probe timed out", driver_error="probe timed out")
    except Exception as exc:
        logging.warning("[transcription] the hardware probe process failed, probing here: %s",
                        errors.exception_report(exc))
        return device.measure_hardware()
    finally:
        if path:
            try:
                os.remove(path)
            except OSError:
                pass


def main(environ=None) -> int:
    """The child: measure, write the answer, exit."""
    environ = os.environ if environ is None else environ
    # Nothing to log to: the parent logs the answer.
    logging.getLogger().addHandler(logging.NullHandler())
    try:
        request = json.loads(environ[ENV_REQUEST])
        out = request["out"]
        for folder in request.get("libraries", ()):
            device.register_cuda_library_directory(folder)
        with open(out, "w", encoding="utf-8") as answer_file:
            json.dump(dataclasses.asdict(device.measure_hardware()), answer_file)
    except Exception:
        return 1
    return 0
