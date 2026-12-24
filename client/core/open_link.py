"""Opening a web address without the window waiting for Windows.

``os.startfile`` returns only once Windows has handed the address to its
program: with the browser closed, or slow to answer, that is as long as it
takes, and the window (and the screen reader with it) stood still meanwhile.
"""

import ctypes
import logging
import os
import sys
import threading

_COINIT_APARTMENTTHREADED = 0x2
_COINIT_DISABLE_OLE1DDE = 0x4


def _with_com(action):
    """Some handlers are COM objects, which a new thread cannot use before this."""
    if sys.platform != "win32":
        return action()
    ole32 = ctypes.windll.ole32
    started = ole32.CoInitializeEx(
        None, _COINIT_APARTMENTTHREADED | _COINIT_DISABLE_OLE1DDE) >= 0
    try:
        return action()
    finally:
        if started:
            ole32.CoUninitialize()


def _open(url, fallback):
    try:
        _with_com(lambda: os.startfile(url))
    except Exception as error:
        logging.info("[open_link] the system refused the address (%s); "
                     "asking for the browser", type(error).__name__)
        fallback(url)


def _browser(url):
    import wx
    wx.CallAfter(wx.LaunchDefaultBrowser, url)


def open_link(url, fallback=_browser):
    """Open *url* in its program, off the calling thread. One thread per link the
    user opens: a program that never answers does not hold back the next one."""
    thread = threading.Thread(target=_open, args=(url, fallback),
                              name="open-link", daemon=True)
    thread.start()
    return thread
