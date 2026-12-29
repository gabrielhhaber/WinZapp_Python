"""Linux speech outputs in accessible_output2's shape.

Uses Speech Dispatcher (the standard Linux speech broker used by Orca):
1. ``speechd`` Python client when available (low-latency, persistent link,
   supports cancel/interrupt).
2. ``spd-say`` CLI fallback when ``speechd`` is not installed.

Reports ``is_system_output() == False`` when a screen reader (Orca) appears
active, so WinZapp's "SAPI fallback" setting behaves naturally on Linux.
"""

import logging
import os
import shutil
import subprocess
import threading


def _orca_running():
    """Best-effort check whether Orca is currently running for this user."""
    uid = os.getuid()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return False
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            if os.stat(f"/proc/{entry}").st_uid != uid:
                continue
            with open(f"/proc/{entry}/comm", encoding="utf-8", errors="replace") as fh:
                if fh.read().strip() == "orca":
                    return True
        except OSError:
            continue
    return False


class SpeechDispatcherOutput:
    name = "Speech Dispatcher"

    def __init__(self):
        self._lock = threading.Lock()
        self._client = None
        self._unavailable = False

    def is_system_output(self):
        return not _orca_running()

    def _get_client(self):
        if self._client is not None:
            return self._client
        if self._unavailable:
            return None
        try:
            import speechd
            client = speechd.SSIPClient("WinZapp")
            self._client = client
            return client
        except Exception:
            logging.debug("[speech_linux] speechd client unavailable", exc_info=True)
            self._unavailable = True
            return None

    def is_active(self):
        return self._get_client() is not None

    def speak(self, text, interrupt=False, **_):
        text = str(text or "").strip()
        if not text:
            return
        with self._lock:
            client = self._get_client()
            if client is None:
                return
            try:
                if interrupt:
                    client.cancel()
                client.speak(text)
            except Exception:
                logging.debug("[speech_linux] speechd speak failed; dropping client", exc_info=True)
                try:
                    client.close()
                except Exception:
                    pass
                self._client = None

    output = speak

    def braille(self, text, **_):
        pass

    def silence(self):
        with self._lock:
            if self._client is None:
                return
            try:
                self._client.cancel()
            except Exception:
                pass


class SpdSayOutput:
    name = "spd-say"

    def __init__(self):
        self._proc = None
        self._lock = threading.Lock()

    def is_system_output(self):
        return not _orca_running()

    def is_active(self):
        return shutil.which("spd-say") is not None

    def speak(self, text, interrupt=False, **_):
        text = str(text or "").strip()
        exe = shutil.which("spd-say")
        if not text or not exe:
            return
        with self._lock:
            if interrupt and self._proc is not None and self._proc.poll() is None:
                try:
                    subprocess.Popen([exe, "-C"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError:
                    pass
            try:
                # Pass text after "--" so strings starting with "-" are never parsed as flags.
                self._proc = subprocess.Popen(
                    [exe, "--", text],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                logging.debug("[speech_linux] spd-say failed", exc_info=True)

    output = speak

    def braille(self, text, **_):
        pass

    def silence(self):
        exe = shutil.which("spd-say")
        if not exe:
            return
        try:
            subprocess.Popen([exe, "-C"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass


class LinuxAuto:
    """Drop-in for accessible_output2.outputs.auto.Auto."""

    def __init__(self):
        self.outputs = [SpeechDispatcherOutput(), SpdSayOutput()]

    def get_first_available_output(self):
        for output in self.outputs:
            if output.is_active():
                return output
        return None

    def speak(self, *args, **kwargs):
        output = self.get_first_available_output()
        if output:
            output.speak(*args, **kwargs)

    output = speak

    def braille(self, *args, **kwargs):
        pass

    def silence(self):
        output = self.get_first_available_output()
        if output:
            output.silence()

    def is_system_output(self):
        output = self.get_first_available_output()
        return output.is_system_output() if output else False


def install():
    from accessible_output2.outputs import auto
    auto.Auto = LinuxAuto
