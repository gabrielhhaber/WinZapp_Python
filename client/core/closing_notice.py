"""The one spoken notice of a launch that waits for a closing instance.

No window exists yet, so the notice is speech through the screen reader (or
SAPI when none runs), never a dialog: nothing to answer, nothing that takes
focus, and the start goes on by itself. It is made once per launch, only after
the wait has lasted NOTICE_AFTER seconds (a quick hand-over needs none), never
for a background launch (autostart, an update restart), and, when several
launches wait at the same time, by only one of them: whoever creates the
account's named "notice" mutex first speaks, the others see it exists.
"""
from __future__ import annotations

import hashlib
import logging
import threading

#: Seconds of waiting before the notice is spoken.
NOTICE_AFTER = 1.0
_ERROR_ALREADY_EXISTS = 183
#: Longest a system voice is waited for (a sentence takes about 3 s).
WAIT_FOR_SYSTEM_VOICE_MS = 15000


def _mutex_name(data_dir: str) -> str:
    return "Global\\WinZappClosingNotice_" + hashlib.md5(data_dir.encode("utf-8")).hexdigest()


class ClosingNotice:
    """announce() speaks at most once; release() lets the claim go."""

    def __init__(self, text: str, *, background: bool, data_dir: str,
                 speak=None, claim=None):
        self._text = text
        self._background = background
        self._speak = speak or _speak_with_screen_reader
        self._claim = claim or (lambda: _claim_mutex(_mutex_name(data_dir)))
        self._handle = None
        self.announced = False

    def announce(self) -> bool:
        if self.announced or self._background:
            return False
        self.announced = True
        try:
            first, self._handle = self._claim()
        except Exception:
            logging.debug("[startup] notice claim failed", exc_info=True)
            first = True
        if not first:
            return False
        # A daemon thread: loading a speech driver must never stretch the wait.
        threading.Thread(target=self._speak_safely, name="closing-notice", daemon=True).start()
        return True

    def _speak_safely(self) -> None:
        try:
            self._speak(self._text)
        except Exception:
            logging.debug("[startup] closing notice not spoken", exc_info=True)

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle:
            try:
                import ctypes
                ctypes.windll.kernel32.CloseHandle(handle)
            except Exception:
                pass


def _claim_mutex(name: str):
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    handle = kernel32.CreateMutexW(None, 0, name)
    already = ctypes.get_last_error() == _ERROR_ALREADY_EXISTS
    return (not already), handle


def _speak_with_screen_reader(text: str, auto_factory=None, com=None) -> None:
    """Speak through the first available output, from a worker thread.

    A thread has no COM apartment of its own: without CoInitialize the SAPI
    fallback (no screen reader running) cannot even be created here and the
    notice would silently never be heard (measured: OutputError). SAPI speaks
    asynchronously and stops when its object is released, so for a system
    voice the object is kept until the sentence is done (bounded), and COM is
    released only after every object that used it is gone."""
    if com is None:
        try:
            import pythoncom as com
        except Exception:
            com = None
    initialised = False
    if com is not None:
        try:
            com.CoInitialize()
            initialised = True
        except Exception:
            pass
    auto = output = None
    try:
        if auto_factory is None:
            from core.speech_backend import outputs
            auto_factory = outputs.auto.Auto
        auto = auto_factory()
        output = auto.get_first_available_output()
        if output is None:
            return
        output.speak(text, interrupt=False)
        if output.is_system_output():
            wait = getattr(getattr(output, "object", None), "WaitUntilDone", None)
            if wait is not None:
                wait(WAIT_FOR_SYSTEM_VOICE_MS)
    finally:
        wait = None
        del auto, output
        if initialised:
            # win32com objects can sit in reference cycles: collect them here,
            # in the thread that still has COM, not later on a thread without it.
            import gc
            gc.collect()
            try:
                com.CoUninitialize()
            except Exception:
                pass
