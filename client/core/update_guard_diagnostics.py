"""Allowlisted guardian diagnostics; never permission to install/relaunch.

The guardian (installer/update_guard.c) writes one line: the stage it reached,
or the stage that failed with its Win32 error code, or the batch's exit code.
"""
import re

from core.update_install_guard import read_signal

PHASES = frozenset(("guard_lock", "package_lock", "job_create", "job_configure",
                    "process_create", "ready", "running", "exit_code"))


def diagnostic_summary(path):
    value = read_signal(path)
    stage = re.fullmatch(r"stage:([a-z_]+)", value)
    if stage and stage[1] in PHASES:
        return value
    error = re.fullmatch(r"error:([a-z_]+):([0-9]{1,10})", value)
    if error and error[1] in PHASES and int(error[2]) <= 0xFFFFFFFF:
        return value
    completed = re.fullmatch(r"completed:([0-9]{1,10})", value)
    if completed and int(completed[1]) <= 0xFFFFFFFF:
        return value
    return "unavailable"
