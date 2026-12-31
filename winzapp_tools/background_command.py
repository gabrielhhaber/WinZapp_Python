"""A build step in a child process beside the others.

A build is mostly steps that share nothing but the machine: installing the
server's npm packages, freezing the app, freezing the Neonize bridge. The ones
that run beside the main line write to a log, shown whole when the build
collects them, so two steps never mix their output.
"""

import atexit
import os
import signal
import subprocess
import sys


def stop(process, *, killpg=getattr(os, "killpg", None)) -> None:
    """Ends a command still running (the build stopped before it needed it),
    with every process it started."""
    if process.poll() is not None:
        return
    for sig, wait in ((signal.SIGTERM, 10), (getattr(signal, "SIGKILL", signal.SIGTERM), None)):
        try:
            if killpg is not None:
                killpg(process.pid, sig)
            else:
                process.terminate()
        except OSError:
            return
        try:
            process.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def show(output: bytes) -> None:
    """Writes a log as it is: a Windows runner's console encoding cannot take
    every character npm and PyInstaller print."""
    sys.stdout.flush()
    sys.stdout.buffer.write(output)
    sys.stdout.flush()


class BackgroundCommand:
    """Starts *command* at once, its output in *log_path*."""

    def __init__(self, command, log_path, *, env=None, cwd=None,
                 popen=subprocess.Popen, at_exit=atexit.register):
        self.log_path = log_path
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, "wb") as out:
            # its own session, so stop() ends what the command started too;
            # Windows has none, and there stop() ends only the command itself
            self.process = popen([str(part) for part in command], stdout=out,
                                 stderr=subprocess.STDOUT, env=env, cwd=cwd,
                                 start_new_session=True)
        # a build that stops early does not leave the command running
        at_exit(stop, self.process)

    def finish(self, name, *, output=show) -> None:
        """Waits for the command, shows its log and exits the build if it failed."""
        code = self.process.wait()
        with open(self.log_path, "rb") as handle:
            output(handle.read())
        if code != 0:
            sys.exit(f"{name} failed (exit {code})")
