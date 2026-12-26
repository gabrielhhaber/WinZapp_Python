"""Stop, with an explanation, when WinZapp.exe and _internal do not match.

An update interrupted half-way (before core/update_core_swap.py) or files
copied by hand over a running WinZapp leave the program of one version with the
compiled extensions of another. The first import that meets the mismatch ends
the process with a technical message in English ("The _imaging extension was
built for another version of Pillow or PIL"), which tells nobody what to do.

build.py stamps each build twice: in the module winzapp_build_stamp, which is
inside WinZapp.exe, and in _internal/winzapp_build_stamp.txt. They differ, or
the file is absent, only when the two come from different builds. main.py asks
here before it imports anything that could fail, so this module imports
nothing outside the standard library at load time.
"""

import os
import sys

STAMP_MODULE = "winzapp_build_stamp"
STAMP_FILE = STAMP_MODULE + ".txt"
RELEASES_URL = "https://github.com/gabrielhhaber/WinZapp_Python/releases"

_TITLE = "WinZapp: installation incomplete"
_MESSAGE = (
    "WinZapp cannot open because its program files come from two different "
    "versions. This happens when an update is interrupted.\n\n"
    "To repair it, download WinZappInstaller.exe and install it in the same "
    "folder as before. Your accounts and messages are kept.\n\n"
    "Open the download page now?"
)

_MB_YESNO_ERROR = 0x4 | 0x10
_IDYES = 6


def is_mixed(exe_stamp, internal_dir):
    """True when *internal_dir* is not the one built with *exe_stamp*."""
    try:
        with open(os.path.join(internal_dir, STAMP_FILE), encoding="ascii") as stream:
            return stream.read(256).strip() != exe_stamp
    except FileNotFoundError:
        return True
    except (OSError, UnicodeError):
        return False   # it is there and cannot be read: not evidence of a mix


def _own_stamp():
    """The stamp inside WinZapp.exe, or "" for a run this check is not for: a
    source checkout, the single-file build (one file cannot be mixed), macOS."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return ""
    if os.path.basename(getattr(sys, "_MEIPASS", "")) != "_internal":
        return ""
    try:
        return __import__(STAMP_MODULE).STAMP
    except (ImportError, AttributeError):
        return ""


def _texts():
    """(title, message) in the user's language. The catalog may be of the older
    version, or its loader may be what is broken: then in English."""
    try:
        from startup_i18n import startup_i18n
        i18n = startup_i18n()
        texts = i18n.t("mixed_install_title"), i18n.t("mixed_install_message")
        if texts[0] != "mixed_install_title" and texts[1] != "mixed_install_message":
            return texts
    except Exception:
        pass
    return _TITLE, _MESSAGE


def stop_if_mixed():
    """Explain and leave when this installation cannot work; else do nothing."""
    stamp = _own_stamp()
    if not stamp or not is_mixed(stamp, sys._MEIPASS):
        return
    import ctypes
    title, message = _texts()
    if ctypes.windll.user32.MessageBoxW(0, message, title, _MB_YESNO_ERROR) == _IDYES:
        try:
            os.startfile(RELEASES_URL)
        except OSError:
            pass
    os._exit(3)
