"""Log wx.MessageBox calls on Linux without recording message text.

Mirrors macos/winzapp_mac/diagnostics_mac.py, storing the rotating log
under $XDG_STATE_HOME/WinZapp/message-boxes.log.
"""

import logging
import os
import time
import traceback

import wx

from . import paths_linux

_orig_message_box = wx.MessageBox
LOG_DIR = paths_linux.state_base_dir()
MAX_BYTES = 256 * 1024


def persistent_entry(caption, message, stack, when=None):
    from core.pii_redaction import redact_phone
    when = when or time.strftime("%Y-%m-%d %H:%M:%S")
    return redact_phone(f"{when} {caption!r} | {len(str(message))} characters\n{stack}\n")


def _rotate(path, max_bytes=MAX_BYTES):
    try:
        if os.path.getsize(path) > max_bytes:
            os.replace(path, path + ".1")
    except OSError:
        pass


def _logged_message_box(message, caption=wx.MessageBoxCaptionStr, style=wx.OK | wx.CENTRE,
                        parent=None, x=wx.DefaultCoord, y=wx.DefaultCoord):
    try:
        stack = "".join(traceback.format_stack(limit=8)[:-1])
        logging.warning("[message-box] %r | %d characters\n%s", caption, len(str(message)), stack)
        os.makedirs(LOG_DIR, exist_ok=True)
        path = os.path.join(LOG_DIR, "message-boxes.log")
        _rotate(path)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(persistent_entry(caption, message, stack))
    except Exception:
        pass
    return _orig_message_box(message, caption, style, parent, x, y)


def install():
    wx.MessageBox = _logged_message_box
