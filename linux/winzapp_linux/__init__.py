"""Linux compatibility layer for WinZapp.

Everything here is installed by linux/launcher.py (development) or the
PyInstaller runtime hook (frozen/Flatpak builds) before WinZapp's own
client/main.py is imported, so upstream files need no Linux-specific edits
and upstream merges stay clean.
"""

import sys


def install():
    if not sys.platform.startswith("linux"):
        return
    from . import paths_linux
    paths_linux.install()  # first: other modules bind app_paths names on import
    from . import accessibility_linux
    accessibility_linux.install()  # before any ui module subclasses wx.Accessible
    from . import listctrl_linux
    listctrl_linux.install()  # before any ui module subclasses wx.ListCtrl
    from . import (
        audio_linux,
        autostart_linux,
        camera_linux,
        coord_linux,
        diagnostics_linux,
        focus_linux,
        hotkey_linux,
        lifecycle_linux,
        menubar_linux,
        notify_linux,
        platform_linux,
        profile_lock_linux,
        restart_linux,
        server_linux,
        sound_linux,
        speech_linux,
        spell_linux,
        strings_linux,
    )
    coord_linux.install()  # before main.py's start-up gate reads any lease
    diagnostics_linux.install()
    speech_linux.install()
    autostart_linux.install()
    sound_linux.install()
    audio_linux.install()
    menubar_linux.install()
    strings_linux.install()
    notify_linux.install()
    lifecycle_linux.install()
    server_linux.install()
    restart_linux.install()
    platform_linux.install()
    spell_linux.install()
    camera_linux.install()
    hotkey_linux.install()
    focus_linux.install()
    profile_lock_linux.install()
