"""Speech-output gate for accessible_output2's Auto class, honoring the two
Settings > Acessibilidade toggles (settings["accessibility"]).

self.speak_output (MainWindow) is the one object every spoken announcement in
the app funnels through — MainWindow.output() and every direct
self.speak_output.output(...) / main_window.speak_output.output(...) call
site (main.py, conversations.py, websocket_client.py, connect.py). Wrapping
it here, rather than gating each call site, makes both toggles apply
everywhere at once.
"""

import time

from core import ui_latency


def _record_speech(seconds, action, output):
    """Report a slow speech call by driver class (``Jaws``, ``NVDA``,
    ``SAPI5``) and thread; never the text."""
    driver = type(output).__name__ if output else "none"
    thread = "UI thread" if ui_latency.on_main_thread() else "worker"
    ui_latency.speech_reporter.record(seconds, f"{action} {driver}, {thread}")


def own_process_has_foreground() -> bool:
    """True when the window the user is working in belongs to this process.

    Process-wide on purpose, not ``MainWindow.IsActive()``: a modal dialog, the
    call window or the settings window is WinZapp too, and speech is also
    raised from worker threads, where Windows answers "no active window".
    Fails open (True) off Windows or on any error, so a lookup problem never
    silences the app.
    """
    try:
        import ctypes
        import os
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value == os.getpid()
    except Exception:
        return True


class AccessibleSpeechOutput:
    """Wraps an accessible_output2 Auto instance (or anything exposing the
    same ``.outputs`` list and ``.get_first_available_output()`` method) and
    gates every call on the current accessibility settings.

    - extended_sr_compat_enabled (default True): master switch. When False,
      nothing is ever spoken through here — the user is assumed to rely on
      the visual UI only.
    - sapi_fallback_enabled (default True): when False, only ever speak
      through a real screen reader (``is_system_output() == False`` — NVDA,
      JAWS, ...), never the system SAPI voice that accessible_output2's Auto
      would otherwise always fall back to (SAPI5 reports ``is_active()``
      unconditionally True). Re-evaluated on every call — ``is_active()``
      queries the screen reader live — so turning the screen reader off
      mid-session silences WinZapp immediately instead of keeping whatever
      was active at startup.

    - speak_in_background (default False): when False, speech is dropped while
      no WinZapp window has the foreground (``foreground_getter``, default
      :func:`own_process_has_foreground`), so announcements never interrupt
      work in another application. Applies to every spoken announcement,
      new-version notices included. ``silence()`` is not gated. A call
      passing ``even_in_background=True`` skips this gate only: it answers a
      key the user pressed for WinZapp from another application (the virtual
      buffer's system-wide keys), so it interrupts nothing.

    ``suppressed_getter``, when given, is polled on every ``output()`` call:
    while it returns True, the call is dropped silently instead of being
    spoken. This backs Settings > Conteúdo Falado's "silence while recording
    a voice message" toggle — sounds still play (they don't go through this
    class), only speech is muted. ``silence()`` bypasses this check on
    purpose: it exists specifically to cut off speech that's already in
    flight (e.g. the screen reader's own focus announcement on the Enviar
    button when a recording starts), which must run even though the
    suppression window is what triggered it.
    """

    def __init__(self, auto_output, settings_getter, suppressed_getter=None,
                 foreground_getter=None):
        self._foreground_getter = foreground_getter or (lambda: own_process_has_foreground())
        self._auto = auto_output
        self._settings_getter = settings_getter
        self._suppressed_getter = suppressed_getter

    def _resolve_output(self):
        cfg = self._settings_getter().get("accessibility", {})
        if not cfg.get("extended_sr_compat_enabled", True):
            return None
        if cfg.get("sapi_fallback_enabled", True):
            return self._auto.get_first_available_output()
        for output in self._auto.outputs:
            if not output.is_system_output() and output.is_active():
                return output
        return None

    def output(self, text, even_in_background=False, **options):
        if self._suppressed_getter is not None and self._suppressed_getter():
            return
        cfg = self._settings_getter().get("accessibility", {})
        if (not even_in_background and not cfg.get("speak_in_background", False)
                and not self._foreground_getter()):
            return
        # Choosing the output asks each screen reader whether it runs (a COM
        # call for JAWS, an RPC for NVDA) and speaking hands it the text, both
        # on the calling thread, often the UI one. How long that takes
        # depends on the screen reader, so it is timed per driver.
        started = time.monotonic()
        output = None
        try:
            output = self._resolve_output()
            if output:
                output.speak(text, **options)
        finally:
            _record_speech(time.monotonic() - started, "speak", output)

    def speak(self, text, **options):
        self.output(text, **options)

    def silence(self):
        """Immediately cancel whatever the resolved output is currently
        saying or has queued. Used to cut off a screen reader's own focus
        announcement, not just future output() calls."""
        # Resolved through the SAME gate as output(), never a laxer one. A
        # separate resolver here skipped extended_sr_compat_enabled, whose
        # documented contract (see this class's docstring) is that the app
        # never calls into accessible_output2 at all when it is off — so a
        # user who turned it off but still runs NVDA for the rest of Windows
        # had their screen reader cut off by WinZapp anyway. It also fell
        # through to get_first_available_output(), reaching SAPI even with
        # sapi_fallback_enabled off.
        started = time.monotonic()
        output = self._resolve_output()
        if output and hasattr(output, "silence"):
            try:
                output.silence()
            except Exception:
                pass
        _record_speech(time.monotonic() - started, "silence", output)

    def silence_screen_reader_focus(self):
        """Cancel a native screen-reader focus announcement.

        This is intentionally narrower than :meth:`silence`: it never touches
        system/SAPI outputs, but it may contact an active real screen reader
        even when ``extended_sr_compat_enabled`` is off. That exception is
        needed only for focus events generated by Windows itself; disabling
        WinZapp's extended announcements must not make the automatically
        focused voice-message Send button start talking again.
        """
        for output in getattr(self._auto, "outputs", ()):
            try:
                if output.is_system_output() or not output.is_active():
                    continue
                if hasattr(output, "silence"):
                    output.silence()
            except Exception:
                continue
