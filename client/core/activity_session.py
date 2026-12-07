"""One spoken announcement per continuous typing/recording session.

The official apps do not send "composing"/"recording" once: while the person
keeps typing or recording they repeat it about every 10 seconds (a 30-second
voice note was seen producing a "recording" event at 17.4 s, 27.5 s and
37.9 s, then "paused"). The visible indicator expires after
``contact_presence.ACTIVITY_SECONDS`` (10 s), so a repeat that lands a fraction
after that looked like a brand-new start and was announced again.

A session lasts from the first event of a kind until "paused"/offline, a
change of kind, or ``SESSION_SECONDS`` without any event of that kind. Only
the first event of a session is spoken. This is independent of the engine:
WPPConnect and Neonize both feed ``MainWindow.on_presence_update``.
"""
import time

SESSION_SECONDS = 30
ENDING_STATES = frozenset(("paused", "unavailable"))


def note_activity(sessions: dict, key, kind: str, *, now=None) -> bool:
    """Record a composing/recording event of *kind* for *key*; True when it
    starts a session (and should be announced), False when it continues one."""
    now = time.monotonic() if now is None else now
    previous = sessions.get(key)
    sessions[key] = (kind, now)
    if previous is None:
        return True
    return previous[0] != kind or now - previous[1] >= SESSION_SECONDS


def end_activity(sessions: dict, key) -> None:
    """The person stopped (explicit "paused" or went offline): the next
    composing/recording event is a new session."""
    sessions.pop(key, None)
