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

A child costs a process start, so its answer is reused for REUSE_SECONDS: one
transcription asks twice, a dictation three times and call captions once per
phrase. A change to the CUDA libraries on disk drops it at once. The running
children are killed when WinZapp closes (stop_for_exit()), and each ends
itself after TIMEOUT_SECONDS, so none is left holding the program files.
"""

from __future__ import annotations

import dataclasses
import faulthandler
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time

from core.transcription import device, errors

#: The argument that makes WinZapp's executable this process.
WORKER_FLAG = "--hardware-probe-worker"
#: JSON handed over in the environment: the answer file and the CUDA folders.
ENV_REQUEST = "WINZAPP_HARDWARE_PROBE"
#: The answer file's name; listed in temp_sweep.PREFIXES.
TEMP_PREFIX = "winzapp-hwprobe-"
#: A healthy probe takes a few seconds; past this the driver is stuck.
TIMEOUT_SECONDS = 60
#: How long an answer is reused. Only the free memory figures can move in it.
REUSE_SECONDS = 60

# One probe at a time: callers that arrive together share one child.
_probe_lock = threading.Lock()
_last = None                     # (monotonic time, library generation, answer)
# Its own lock, so stop_for_exit() never waits for a probe.
_children_lock = threading.Lock()
_children = set()
_closing = False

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


def probe(popen=subprocess.Popen, clock=time.monotonic, fresh=False) -> device.HardwareProbe:
    """Measure in a child process, or give a recent answer. Never raises.
    `fresh` measures again, unless the recent answer found no video memory to
    measure: a process a message would tell a machine with no card nothing."""
    global _last
    with _probe_lock:
        generation = device.cuda_library_generation()
        if (_last is not None and _last[1] == generation
                and clock() - _last[0] < REUSE_SECONDS
                and not (fresh and _last[2].free_vram_mb is not None)):
            return _last[2]
        answer, measured = _ask_child(popen)
        if measured:
            _last = (clock(), generation, answer)
        return answer


def _ask_child(popen):
    """(answer, whether it is a measurement worth reusing).

    A child that cannot be started is measured here instead: the card then
    stays awake, which is better than transcribing on the processor without
    saying why. A child that hangs or dies is not repeated here, where the same
    driver fault would hang or take down WinZapp itself.
    """
    path = ""
    proc = None
    try:
        handle, path = tempfile.mkstemp(prefix=TEMP_PREFIX, suffix=".json")
        os.close(handle)
        env = dict(os.environ)
        env[ENV_REQUEST] = json.dumps(
            {"out": path, "libraries": list(device.cuda_library_directories())})
        with _children_lock:
            if _closing:
                return _unknown("WinZapp is closing"), False
            proc = popen(worker_command(), env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _children.add(proc)
    except Exception as exc:
        _remove(path)
        logging.warning("[transcription] the hardware probe process did not start, "
                        "probing here: %s", errors.exception_report(exc))
        return device.measure_hardware(), True
    try:
        code = proc.wait(TIMEOUT_SECONDS)
        if code:
            return _unknown(f"probe process ended with {code}"), False
        with open(path, encoding="utf-8") as answer_file:
            answer = decode(json.load(answer_file))
        logging.info("[transcription] hardware probe: %s", answer)
        return answer, True
    except subprocess.TimeoutExpired:
        _kill(proc)
        return _unknown(f"probe timed out after {TIMEOUT_SECONDS}s"), False
    except Exception as exc:
        _kill(proc)
        return _unknown(f"probe: {type(exc).__name__}"), False
    finally:
        with _children_lock:
            _children.discard(proc)
        _remove(path)


def _unknown(why) -> device.HardwareProbe:
    """The answer when the card could not be checked: RAM, which is safe to
    read here, and the reason."""
    logging.warning("[transcription] the hardware could not be checked: %s", why)
    total, available, _error = device._probe_ram_mb()
    return device.HardwareProbe(total_ram_mb=total, available_ram_mb=available,
                                cuda_probe_error=why, driver_error=why)


def _kill(proc) -> None:
    try:
        proc.kill()
        proc.wait(5)
    except Exception:
        pass


def _remove(path) -> None:
    if path:
        try:
            os.remove(path)
        except OSError:
            pass


def stop_for_exit() -> None:
    """Kill any probe still running and start no more. The child is WinZapp's
    own program: left running, an update could not copy over it."""
    global _closing
    with _children_lock:
        _closing = True
        children = list(_children)
    for proc in children:
        _kill(proc)


def main(environ=None, watchdog=faulthandler) -> int:
    """The child: measure, write the answer, exit."""
    environ = os.environ if environ is None else environ
    # A stuck driver must not leave this process behind a closed WinZapp.
    # faulthandler's own C thread: a driver call holding the GIL cannot stop it.
    sink = open(os.devnull, "w")
    watchdog.dump_traceback_later(TIMEOUT_SECONDS, exit=True, file=sink)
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
    finally:
        watchdog.cancel_dump_traceback_later()
        sink.close()
    return 0
