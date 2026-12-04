"""Tells the client when whatsmeow keeps failing to decrypt (issue #1040).

A user saw, over days, "mismatching MAC", "no valid sessions", one-time-key
(prekey) errors and "didn't find app state key" in the engine's log, and voice
notes reaching only part of a large group. The cause is unconfirmed (a key
store that drifted from what WhatsApp expects is one hypothesis), so this only
observes: it counts those log lines and, when a burst passes THRESHOLD inside
WINDOW seconds, sends one `key-store-health` event, then stays quiet for
COOLDOWN seconds. It deletes nothing.

Go's log lines carry no session name (as in pairing_repair.py), so the event
goes to every connected session; the client's wording says "may".
Pure functions and a log handler, tested in test_key_health.py.
"""
import logging
import threading
import time

LOGGER = "whatsmeow"
#: failures inside WINDOW seconds that make a burst
THRESHOLD = 8
WINDOW = 600.0
#: seconds of silence after a warning
COOLDOWN = 6 * 3600.0

MAC, SESSION, PREKEY, APP_STATE = "mac", "session", "prekey", "app_state"

_MARKERS = (
    (MAC, "mismatching mac"),
    (MAC, "invalid mac"),
    (SESSION, "no valid sessions"),
    (SESSION, "no session"),
    (PREKEY, "prekey"),
    (PREKEY, "one-time key"),
    (APP_STATE, "didn't find app state key"),
    (APP_STATE, "didn't find app state sync key"),
)


def error_kind(text):
    """MAC, SESSION, PREKEY or APP_STATE when the log line is a key-store
    failure, else None."""
    lowered = str(text).lower()
    if "error" not in lowered and "failed" not in lowered and "didn't find" not in lowered:
        return None
    for kind, marker in _MARKERS:
        if marker in lowered:
            return kind
    return None


class Monitor:
    """Sliding-window counter; `note(kind)` returns the per-kind counts of the
    burst exactly when a warning is due, else None."""

    def __init__(self, clock=time.monotonic, threshold=THRESHOLD, window=WINDOW,
                 cooldown=COOLDOWN):
        self._clock = clock
        self._threshold = threshold
        self._window = window
        self._cooldown = cooldown
        self._lock = threading.Lock()
        self._seen = []                 # (time, kind)
        self._warned_at = None

    def note(self, kind):
        now = self._clock()
        with self._lock:
            self._seen = [(t, k) for t, k in self._seen if now - t <= self._window]
            self._seen.append((now, kind))
            if len(self._seen) < self._threshold:
                return None
            if self._warned_at is not None and now - self._warned_at < self._cooldown:
                return None
            self._warned_at = now
            counts = {}
            for _, k in self._seen:
                counts[k] = counts.get(k, 0) + 1
            self._seen = []
            return counts


class Handler(logging.Handler):
    def __init__(self, on_burst, monitor=None):
        super().__init__(logging.WARNING)
        self.monitor = monitor or Monitor()
        self.on_burst = on_burst

    def emit(self, record):
        try:
            kind = error_kind(record.getMessage())
            if kind:
                counts = self.monitor.note(kind)
                if counts:
                    self.on_burst(counts)
        except Exception:
            self.handleError(record)


def notice(session_name, counts) -> dict:
    return {"session": session_name, "counts": dict(counts)}


def install(connected_sessions):
    """Attaches the handler to whatsmeow's log. `connected_sessions()` returns
    the sessions that can receive the event. Returns the handler."""
    def on_burst(counts):
        logging.getLogger("bridge").warning("key store failures in a burst: %s", counts)
        for s in connected_sessions():
            s.emit("key-store-health", notice(s.name, counts))
    handler = Handler(on_burst)
    logging.getLogger(LOGGER).addHandler(handler)
    return handler
