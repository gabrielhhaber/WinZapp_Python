"""Win32 process, elevation and global-hotkey helpers used by MainWindow.

Moved out of main.py; main.py re-exports the names it still uses.
"""

import ctypes
import ctypes.wintypes
import logging
import threading
import time
import wx


def _is_elevated() -> bool:
    """Return True when the current process holds an elevated (admin) token."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class _HotkeyManager:
    """
    Registers a Windows global hotkey (RegisterHotKey) and calls a callback
    on the wx main thread when the hotkey is pressed from any application.

    A background thread owns the Win32 message loop (GetMessageW) so WM_HOTKEY
    is received even when WinZapp is minimised or in the background.

    RegisterHotKey ties the registration to the CALLING THREAD's message
    queue, not to the process — reported live by multiple users as "the
    hotkey just stops working out of nowhere, with the key combo passing
    straight through to whatever window is active, and the app never
    notices". Two real gaps made that possible and invisible:
      1. RegisterHotKey failing (e.g. another app transiently holds the same
         combo right at boot) was only ever tried once, and logged via a
         bare print() — which goes to stdout, not stderr, so it never even
         reached log.log in a windowed/frozen build (setup_logging() only
         redirects stderr). Retried below, and now logged with logging.error.
      2. Nothing ever re-affirmed the registration was still alive after
         that. A periodic refresh (unregister + re-register every few
         minutes) below is a low-cost way to self-heal from a registration
         silently dropped by Windows (e.g. around a display/power state
         change) without waiting for the user to notice and restart the app.
    """

    _WM_HOTKEY = 0x0312
    _HOTKEY_ID = 1
    # How often to unregister + re-register as a self-healing refresh, and
    # the retry cadence used only while the very first registration attempt
    # is still failing (e.g. another app transiently holds the combo).
    _REFRESH_INTERVAL_SECONDS = 5 * 60
    _RETRY_INTERVAL_SECONDS = 15

    def __init__(self, vk: int, mod: int, callback, *, retry_seconds: float | None = None):
        self._vk       = vk
        self._mod      = mod
        self._callback = callback
        # A key held only for a moment (a ringing call) retries sooner.
        self._retry_seconds = retry_seconds or self._RETRY_INTERVAL_SECONDS
        self._stop     = threading.Event()
        self._thread_id = 0  # Win32 id of the loop's thread, for stop() to wake it
        self._thread   = threading.Thread(target=self._run, daemon=True, name="win32_helpers-init")
        self._thread.start()

    def _register(self) -> bool:
        user32 = ctypes.windll.user32
        # MOD_NOREPEAT (0x4000) suppresses the flood of WM_HOTKEY messages that
        # holding the key down would otherwise generate.
        _MOD_NOREPEAT = 0x4000
        if user32.RegisterHotKey(None, self._HOTKEY_ID, self._mod | _MOD_NOREPEAT, self._vk):
            return True
        # Some keyboard layouts / older Windows builds reject MOD_NOREPEAT;
        # fall back to a plain registration so the hotkey still works.
        return bool(user32.RegisterHotKey(None, self._HOTKEY_ID, self._mod, self._vk))

    def _run(self):
        user32   = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        class _POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.wintypes.LONG), ("y", ctypes.wintypes.LONG)]

        class _MSG(ctypes.Structure):
            _fields_ = [
                ("hwnd",    ctypes.wintypes.HWND),
                ("message", ctypes.wintypes.UINT),
                ("wParam",  ctypes.wintypes.WPARAM),
                ("lParam",  ctypes.wintypes.LPARAM),
                ("time",    ctypes.wintypes.DWORD),
                ("pt",      _POINT),
            ]

        self._thread_id = kernel32.GetCurrentThreadId()
        registered = self._register()
        if not registered:
            logging.error(
                "[HotkeyManager] RegisterHotKey failed (error=%s) — will keep "
                "retrying every %ds instead of giving up silently.",
                kernel32.GetLastError(), self._retry_seconds,
            )

        msg = _MSG()
        last_refresh = time.time()
        last_retry = time.time()
        while not self._stop.is_set():
            # MsgWaitForMultipleObjects with a 200 ms timeout so we can check _stop.
            # 0x0088 = QS_HOTKEY | QS_POSTMESSAGE — wake up immediately when a
            # WM_HOTKEY (posted message) arrives instead of waiting for the timeout.
            try:
                ctypes.windll.user32.MsgWaitForMultipleObjects(
                    0, None, False, 200, 0x0088  # QS_HOTKEY | QS_POSTMESSAGE
                )
                if self._stop.is_set():
                    break
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # PM_REMOVE
                    if msg.message == self._WM_HOTKEY:
                        wx.CallAfter(self._callback)
            except Exception:
                # Never let a single bad iteration silently kill this thread —
                # that used to mean the hotkey stopped working forever with no
                # trace anywhere, since Windows auto-unregisters a hotkey tied
                # to a thread that's gone.
                logging.exception("[HotkeyManager] Error in hotkey message loop")

            now = time.time()
            if not registered and now - last_retry >= self._retry_seconds:
                last_retry = now
                registered = self._register()
                if registered:
                    logging.info("[HotkeyManager] RegisterHotKey succeeded on retry.")
                    last_refresh = now
            elif registered and now - last_refresh >= self._REFRESH_INTERVAL_SECONDS:
                # Self-healing refresh: re-affirm the registration is still
                # alive even though nothing told us it wasn't. Cheap, and the
                # only way to recover from a silent drop without a restart.
                last_refresh = now
                try:
                    user32.UnregisterHotKey(None, self._HOTKEY_ID)
                except Exception:
                    pass
                if not self._register():
                    registered = False
                    logging.warning(
                        "[HotkeyManager] Periodic refresh failed to re-register "
                        "the hotkey (error=%s) — will keep retrying.",
                        kernel32.GetLastError(),
                    )

        if registered:
            user32.UnregisterHotKey(None, self._HOTKEY_ID)

    def stop(self, wait: bool = False):
        """Unregister the key. With ``wait`` it is free again on return, for a
        caller about to register the same combination straight away."""
        self._stop.set()
        if not wait or self._thread is threading.current_thread():
            return
        if self._thread_id:
            # WM_NULL wakes the loop's wait at once instead of at its next
            # 200 ms timeout, so the UI thread waiting here is not held up.
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, 0, 0, 0)
            except Exception:
                pass
        self._thread.join(timeout=1.0)


def _vk_mod_to_str(vk: int, mod: int) -> str:
    """Convert a (vk, mod) pair to a human-readable string like 'Ctrl+Shift+A'."""
    parts = []
    if mod & 0x0002: parts.append("Ctrl")   # MOD_CONTROL
    if mod & 0x0001: parts.append("Alt")    # MOD_ALT
    if mod & 0x0004: parts.append("Shift")  # MOD_SHIFT
    if mod & 0x0008: parts.append("Win")    # MOD_WIN
    vk_names = {
        0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x1B: "Esc",
        0x20: "Space", 0x21: "PgUp", 0x22: "PgDn", 0x23: "End",
        0x24: "Home", 0x25: "Left", 0x26: "Up", 0x27: "Right",
        0x28: "Down", 0x2D: "Ins", 0x2E: "Del", 0x70: "F1",
        0x71: "F2", 0x72: "F3", 0x73: "F4", 0x74: "F5", 0x75: "F6",
        0x76: "F7", 0x77: "F8", 0x78: "F9", 0x79: "F10",
        0x7A: "F11", 0x7B: "F12",
    }
    if vk in vk_names:
        parts.append(vk_names[vk])
    elif 0x30 <= vk <= 0x39:
        parts.append(chr(vk))
    elif 0x41 <= vk <= 0x5A:
        parts.append(chr(vk))
    else:
        parts.append(f"#{vk:02X}")
    return "+".join(parts)


def _get_short_path_name(long_path: str) -> str:
    """Return Windows short (8.3) path to avoid PostgreSQL initdb failures
    when the install path contains accented characters (e.g. 'Área de Trabalho')."""
    try:
        buf_size = ctypes.windll.kernel32.GetShortPathNameW(long_path, None, 0)
        if buf_size:
            buf = ctypes.create_unicode_buffer(buf_size)
            if ctypes.windll.kernel32.GetShortPathNameW(long_path, buf, buf_size):
                return buf.value
    except Exception:
        pass
    return long_path


# Identifier for the Ctrl+Shift+0 Win32 hotkey (see
# MainWindow._set_bookmark_zero_hotkey). ::RegisterHotKey() only accepts ids
# in 0x0000-0xBFFF for an application, so this cannot be a wx.NewIdRef()
# (those are negative) — it is a fixed constant instead, and doubles as the
# wx.EVT_HOTKEY binding id.
BOOKMARK_ZERO_HOTKEY_ID = 0xB000
