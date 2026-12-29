"""Restart WinZapp the Linux way (core/app_restart.py's restart_this_program).

Replaces upstream's Windows cmd.exe batch waiter with a detached /bin/sh
script that waits for this process to exit (bounded by
app_restart.WAIT_PASSES one-second checks) and launches the same binary,
AppImage, Flatpak app, or dev launcher with the non-transient arguments.
"""

import logging
import os
import subprocess
import sys

from . import paths_linux

LOG = "[restart_linux]"

RESTART_SCRIPT = """pid="$1"; limit="$2"; log="$3"; shift 3
n=0
while kill -0 "$pid" 2>/dev/null; do
  n=$((n + 1))
  if [ "$n" -ge "$limit" ]; then
    [ -n "$log" ] && echo "the previous run did not end - not restarting" >> "$log"
    exit 1
  fi
  sleep 1
done
[ -n "$log" ] && echo "restarting WinZapp" >> "$log"
exec "$@"
"""


def kept_arguments(argv, transient):
    """This run's arguments that the next run keeps."""
    return [a for a in list(argv)[1:] if a not in transient]


def restart_command(executable, argv, frozen, launcher, transient,
                    *, flatpak_id="", appimage=""):
    """Command executed once the previous WinZapp process exits."""
    kept = kept_arguments(argv, transient)
    if flatpak_id:
        return ["flatpak-spawn", "--host", "flatpak", "run", flatpak_id] + kept
    if appimage:
        return [appimage] + kept
    if frozen:
        return [os.path.realpath(executable)] + kept
    return [executable, os.path.abspath(launcher)] + kept


def helper_command(pid, command, log_path, passes):
    return ["/bin/sh", "-c", RESTART_SCRIPT, "winzapp-restart",
            str(int(pid)), str(int(passes)), log_path or "", *command]


def start_helper(pid, command, log_path, passes, environment, popen=None):
    try:
        (popen or subprocess.Popen)(
            helper_command(pid, command, log_path, passes),
            env=environment,
            start_new_session=True,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except (OSError, ValueError):
        logging.exception("%s could not start the restart helper", LOG)
        return False


def _launcher_path():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "launcher.py")


def restart_this_program(script_path="", log_path="", popen=None):
    from core import app_restart
    from update_relaunch import relaunch_environment

    frozen = bool(getattr(sys, "frozen", False))
    flatpak_id = os.environ.get("FLATPAK_ID", "") if paths_linux.is_flatpak() else ""
    appimage = os.environ.get("APPIMAGE", "")
    command = restart_command(
        sys.executable, sys.argv, frozen, _launcher_path(),
        app_restart.TRANSIENT_ARGUMENTS,
        flatpak_id=flatpak_id, appimage=appimage,
    )
    started = start_helper(
        os.getpid(), command, log_path, app_restart.WAIT_PASSES,
        relaunch_environment(os.environ), popen,
    )
    if started:
        logging.info("%s restart arranged: %s once pid %s ends", LOG, command[0], os.getpid())
    return started


def install():
    from core import app_restart
    app_restart.restart_this_program = restart_this_program
