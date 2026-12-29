"""Linux versions of client/autostart.py's Windows-only functions.

Single instance: an exclusive flock on a lock file inside the account's
data folder (the kernel releases it automatically if the process crashes).

Autostart: an XDG desktop entry in $XDG_CONFIG_HOME/autostart/<id>.desktop
running WinZapp with --background at login. Inside Flatpak, uses
``flatpak run <FLATPAK_ID> --background``.
"""

import fcntl
import os
import shlex
import sys

from . import paths_linux

DEFAULT_APP_ID = "io.github.gabrielhhaber.WinZapp"
_lock_fh = None


def desktop_id():
    return os.environ.get("FLATPAK_ID") or DEFAULT_APP_ID


def autostart_path():
    return os.path.join(paths_linux._xdg_dir("XDG_CONFIG_HOME", "~/.config"), "autostart", f"{desktop_id()}.desktop")


def acquire_single_instance_mutex() -> bool:
    global _lock_fh
    from app_paths import data_path
    path = os.path.join(data_path(), ".instance.lock")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fh = open(path, "a+")
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    except OSError:
        return True
    _lock_fh = fh
    return True


def _program_arguments():
    if paths_linux.is_flatpak():
        return ["flatpak", "run", desktop_id(), "--background"]
    appimage = os.environ.get("APPIMAGE")
    if appimage:
        return [appimage, "--background"]
    if getattr(sys, "frozen", False):
        return [sys.executable, "--background"]
    launcher = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "launcher.py")
    return [sys.executable, launcher, "--background"]


def get_autostart_command() -> str:
    return " ".join(shlex.quote(a) for a in _program_arguments())


def desktop_entry_content(command=None) -> str:
    cmd = command or get_autostart_command()
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=WinZapp\n"
        "Comment=Accessible WhatsApp desktop client\n"
        f"Exec={cmd}\n"
        f"Icon={desktop_id()}\n"
        "Terminal=false\n"
        "Categories=Network;InstantMessaging;\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def is_autostart_enabled() -> bool:
    return os.path.exists(autostart_path())


def enable_autostart() -> None:
    path = autostart_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(desktop_entry_content())


def disable_autostart() -> None:
    path = autostart_path()
    if os.path.exists(path):
        os.remove(path)


def activate_existing_window() -> None:
    # Superseded by ipc.request_activate(); kept so callers don't break.
    pass


def install():
    import autostart
    autostart.acquire_single_instance_mutex = acquire_single_instance_mutex
    autostart.get_autostart_command = get_autostart_command
    autostart.is_autostart_enabled = is_autostart_enabled
    autostart.enable_autostart = enable_autostart
    autostart.disable_autostart = disable_autostart
    autostart.activate_existing_window = activate_existing_window
