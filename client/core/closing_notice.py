"""The one spoken notice of a launch that waits for a closing instance.

No window exists yet, so the notice is speech through the screen reader (or
SAPI when none runs), never a dialog: nothing to answer, nothing that takes
focus, and the start goes on by itself. It is made once per launch, only after
the wait has lasted NOTICE_AFTER seconds (a quick hand-over needs none), never
for a background launch (autostart), and, when several
launches wait at the same time, by only one of them: whoever creates the
account's named "notice" mutex first speaks, the others see it exists.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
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
        self._speak = speak or (
            lambda text: _speak_with_screen_reader(text, _account_settings(data_dir)))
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


def _account_settings(data_dir: str) -> dict:
    """The account's settings, read without starting anything; {} (the
    defaults) when there are none yet or they cannot be read."""
    try:
        with open(os.path.join(data_dir, "settings.json"), encoding="utf-8") as fh:
            settings = json.load(fh)
        return settings if isinstance(settings, dict) else {}
    except (OSError, ValueError):
        return {}


def _speak_with_screen_reader(text: str, settings: dict, auto_factory=None, com=None) -> None:
    """Speak as the window would, from a worker thread: through
    AccessibleSpeechOutput, so the account's speech settings decide (no system
    voice, or nothing at all, when they say so). No WinZapp window can have the
    foreground yet and the person has just started it, hence even_in_background.

    A thread has no COM apartment of its own: without CoInitialize the SAPI
    fallback (no screen reader running) cannot even be created here and the
    notice would silently never be heard (measured: OutputError). SAPI speaks
    asynchronously and stops when its object is released, so a system voice is
    kept until the sentence is done (bounded; one that said nothing is done at
    once), and COM is released only after every object that used it is gone."""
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
    auto = speech = output = wait = None
    try:
        from core.accessible_speech import AccessibleSpeechOutput
        if auto_factory is None:
            from core.speech_backend import outputs
            auto_factory = outputs.auto.Auto
        auto = auto_factory()
        speech = AccessibleSpeechOutput(auto, lambda: settings)
        speech.output(text, even_in_background=True, interrupt=False)
        for output in auto.outputs:
            wait = getattr(getattr(output, "object", None), "WaitUntilDone", None)
            if wait is not None and output.is_system_output():
                wait(WAIT_FOR_SYSTEM_VOICE_MS)
    finally:
        # Dropping the last references is enough. No gc.collect(): it would run
        # here, in a second thread, while the main one builds its windows.
        del auto, speech, output, wait
        if initialised:
            try:
                com.CoUninitialize()
            except Exception:
                pass
