"""Stop, with an explanation, when WinZapp.exe and _internal do not match.

An update interrupted half-way (before core/update_core_swap.py) or files
copied by hand over a running WinZapp leave the program of one version with the
compiled extensions of another. The first import that meets the mismatch ends
the process with a technical message in English ("The _imaging extension was
built for another version of Pillow or PIL"), which tells nobody what to do.

build.py stamps each build twice: in the module winzapp_build_stamp, which is
inside WinZapp.exe, and in STAMP_FILE below _internal. They differ, or the file
is absent, only when the two come from different builds. main.py asks here
before it imports anything that could fail, so this module imports nothing
outside the standard library at load time.

It answers for the WinZapp.exe that carries it: one from before the stamps, left
by an older updater over a newer _internal, still ends with the technical error.
"""

import os
import sys

STAMP_MODULE = "winzapp_build_stamp"
#: In a folder of its own whose name sorts last ("~" comes after "_", which
#: comes after "Z"): xcopy writes a folder's files before its subfolders, and
#: those in name order, so a copy that stops inside
#: _internal has not reached the stamp yet. build.py writes it here.
STAMP_FILE = os.path.join("~winzapp_stamp", STAMP_MODULE + ".txt")

_TITLE = "WinZapp: installation incomplete"
_MESSAGE = (
    "WinZapp cannot open because its program files come from two different "
    "versions. This happens when an update is interrupted.\n\n"
    "To repair it, download WinZappInstaller.exe and install it in this "
    "folder:\n{folder}\nYour accounts and messages are kept.\n\n"
    "Open the download page now?"
)

#: Yes and No, the error icon, and in front of what is open: nothing else of
#: WinZapp exists yet to bring it forward.
_MB_FLAGS = 0x4 | 0x10 | 0x10000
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


def _download_page(stamp):
    """The page of the version WinZapp.exe is of. Not the list of releases: the
    newest there is almost always an alpha, for someone who may not use them."""
    from config import GITHUB_REPO
    return f"https://github.com/{GITHUB_REPO}/releases/tag/v{stamp.partition('+')[0]}"


def stop_if_mixed():
    """Explain and leave when this installation cannot work; else do nothing."""
    stamp = _own_stamp()
    if not stamp or not is_mixed(stamp, sys._MEIPASS):
        return
    import ctypes
    title, message = _texts()
    message = message.replace("{folder}", os.path.dirname(sys.executable))
    if ctypes.windll.user32.MessageBoxW(0, message, title, _MB_FLAGS) == _IDYES:
        try:
            os.startfile(_download_page(stamp))
        except OSError:
            pass
    os._exit(3)
